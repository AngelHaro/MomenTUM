"""File-backed export queue shared with the isolated Apple Silicon release worker."""

import hashlib
import json
import os
import tempfile
import zipfile
from pathlib import Path

from momentum.pipeline.trainer import ArtifactPackager
from momentum.schemas import FineTuneRun, MacExport


def export_state(
    run: FineTuneRun, packager: ArtifactPackager, policy_file: str, *, submit: bool = False
):
    archive = packager.get_zip_path(run)
    if not policy_file or run.status != "completed" or not run.artifact_ready or not archive:
        return MacExport(), None
    data = Path(policy_file).read_bytes()
    policy = json.loads(data)
    if policy["model_id"] != run.selected_option.model_id:
        return MacExport(), None
    with zipfile.ZipFile(archive) as source:
        try:
            revision = json.loads(source.read(f"{run.task_spec.slug}/adapter/base_revision.json"))
        except KeyError:
            return MacExport(failure_reason="Adapter has no exact base revision."), None
    if revision != {"model_id": policy["model_id"], "revision": policy["revision"]}:
        return MacExport(), None
    policy_hash = hashlib.sha256(data).hexdigest()
    directory = archive.parent.resolve() / "mac-export" / policy_hash
    status = directory / "status.json"
    job_path = directory / "job.json"
    if submit and not job_path.exists():
        directory.mkdir(parents=True, exist_ok=True)
        with archive.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        validation = packager.get_dataset_path(run.run_id, "val")
        if not validation:
            return MacExport(state="failed", failure_reason="Held-out data unavailable."), None
        job = {
            "archive": str(archive.resolve()),
            "archive_sha256": digest,
            "policy_hash": policy_hash,
            "validation": str(validation.resolve()),
            "format": run.task_spec.output_format,
            "target": run.task_spec.target_accuracy,
            "system": run.task_spec.system_prompt,
        }
        with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as tmp:
            json.dump(job, tmp)
        os.replace(tmp.name, job_path)
    result = (
        json.loads(status.read_text(encoding="utf-8"))
        if status.exists()
        else {"state": "queued" if job_path.exists() else "available", "failure_reason": None}
    )
    dmg = directory / "model.dmg"
    if result["state"] == "ready" and (
        not dmg.is_file() or dmg.stat().st_size != result["size_bytes"]
    ):
        result = {"state": "failed", "failure_reason": "Published disk image is unavailable."}
    state = MacExport(**result, compatibility=policy["compatibility"])
    if state.state == "ready":
        state.url = f"/api/v1/runs/{run.run_id}/mac-export/download"
    return state, dmg
