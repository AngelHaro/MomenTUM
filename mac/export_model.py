"""Offline release worker. Run with a reviewed release policy and the API's runs directory."""

import argparse
import fcntl
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def publish(path, payload):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload))
    tmp.replace(path)


def build(job, work, policy, output):
    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer

    adapter = work / "adapter"
    adapter.mkdir()
    with zipfile.ZipFile(job["archive"]) as archive:
        for name in archive.namelist():
            parts = name.split("/")
            if len(parts) == 3 and parts[1] == "adapter" and parts[2] not in {"", ".", ".."}:
                with archive.open(name) as src, (adapter / parts[2]).open("wb") as dst:
                    shutil.copyfileobj(src, dst)
    spec = json.loads((adapter / "base_revision.json").read_text())
    if spec["model_id"] != policy["model_id"] or spec["revision"] != policy["revision"]:
        raise ValueError("Adapter revision has no approved release configuration.")
    from huggingface_hub import snapshot_download

    base = snapshot_download(spec["model_id"], revision=spec["revision"], local_files_only=True)
    tok = AutoTokenizer.from_pretrained(adapter, local_files_only=True)
    model = PeftModel.from_pretrained(
        AutoModelForCausalLM.from_pretrained(
            base, local_files_only=True, torch_dtype=torch.float16
        ),
        adapter,
    ).eval()
    cases = [
        json.loads(line)
        for line in Path(job["validation"]).read_text().splitlines()
        if line.strip()
    ]
    if not cases:
        raise ValueError("Held-out evaluation prompts required.")

    def evaluate_hf(candidate):
        answers = []
        for case in cases:
            prompt = tok.apply_chat_template(
                case["messages"][:-1], tokenize=False, add_generation_prompt=True
            )
            tokens = tok(prompt, return_tensors="pt", add_special_tokens=False)
            with torch.inference_mode():
                out = candidate.generate(**tokens, do_sample=False, max_new_tokens=256)
            answers.append(
                tok.decode(out[0][tokens.input_ids.shape[1] :], skip_special_tokens=True).strip()
            )
        return answers

    original = evaluate_hf(model)
    merged = model.merge_and_unload(safe_merge=True)
    merged_answers = evaluate_hf(merged)
    if original != merged_answers:
        raise ValueError("Merged greedy outputs differ from the adapter reference.")
    merged_dir = work / "merged"
    merged.save_pretrained(merged_dir, safe_serialization=True)
    tok.save_pretrained(merged_dir)
    del model, merged
    import gc

    gc.collect()
    fp16 = work / "fp16.gguf"
    quant = work / "model.gguf"
    for key in ("converter", "quantizer", "runtime"):
        if checksum(Path(policy[key])) != policy[key + "_sha256"]:
            raise ValueError(f"{key} differs from the approved version.")
    subprocess.run(
        [
            sys.executable,
            policy["converter"],
            str(merged_dir),
            "--outtype",
            "f16",
            "--outfile",
            str(fp16),
        ],
        check=True,
    )
    subprocess.run([policy["quantizer"], str(fp16), str(quant), "Q4_K_M"], check=True)
    passed = 0
    for case in cases:
        messages = case["messages"]
        answer = subprocess.run(
            [
                policy["runtime"],
                "-m",
                str(quant),
                "-c",
                "2048",
                "-n",
                "256",
                "--temp",
                "0",
                "--single-turn",
                "--simple-io",
                "--no-display-prompt",
                "-sys",
                messages[0]["content"],
                "-p",
                messages[-2]["content"],
            ],
            text=True,
            capture_output=True,
            check=True,
            timeout=300,
        ).stdout.strip()
        expected = messages[-1]["content"].strip()
        if job["format"] == "json":
            try:
                passed += json.loads(expected) == json.loads(answer)
            except ValueError:
                continue
        else:
            passed += answer == expected
    if passed / len(cases) < job["target"]:
        raise ValueError(
            f"Q4_K_M exact-match score {passed}/{len(cases)} is below the task threshold."
        )
    system = work / "system.txt"
    system.write_text(job["system"])
    subprocess.run(
        [
            Path(__file__).with_name("build-release.sh"),
            quant,
            policy["runtime"],
            policy["licenses"],
            system,
            policy["version"],
            output,
        ],
        check=True,
    )
    return {
        "quality": {"passed": passed, "total": len(cases)},
        "sha256": checksum(output),
        "size_bytes": output.stat().st_size,
        "state": "ready",
        "failure_reason": None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs_dir", type=Path)
    parser.add_argument(
        "policy", type=Path, help="Reviewed release policy matching the API configuration"
    )
    args = parser.parse_args()
    policy = json.loads(args.policy.read_text())
    for directory in args.runs_dir.resolve().glob("*/mac-export/*"):
        job_file = directory / "job.json"
        if not job_file.is_file():
            continue
        with (directory / "worker.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                continue
            status = directory / "status.json"
            if status.exists() and json.loads(status.read_text())["state"] in {"ready", "failed"}:
                continue
            job = json.loads(job_file.read_text())
            if job["policy_hash"] != checksum(args.policy):
                continue
            try:
                publish(status, {"state": "exporting", "failure_reason": None})
                with tempfile.TemporaryDirectory(dir=directory) as tmp:
                    work = Path(tmp)
                    output = work / "model.dmg"
                    if checksum(Path(job["archive"])) != job["archive_sha256"]:
                        raise ValueError("Training archive changed after export request.")
                    result = build(job, work, policy, output)
                    output.replace(directory / "model.dmg")
                    publish(status, result)
            except Exception as exc:
                publish(status, {"state": "failed", "failure_reason": str(exc)})


if __name__ == "__main__":
    main()
