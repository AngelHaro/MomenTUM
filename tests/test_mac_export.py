import json
import zipfile
from pathlib import Path
from types import SimpleNamespace

from momentum.pipeline.mac_export import export_state
from momentum.pipeline.trainer import ArtifactPackager


def test_mac_export_queue_survives_refresh_and_requires_published_image(tmp_path: Path):
    packager = ArtifactPackager(str(tmp_path))
    run = SimpleNamespace(
        run_id="demo",
        status="completed",
        artifact_ready=True,
        task_spec=SimpleNamespace(
            slug="model", output_format="json", target_accuracy=0.9, system_prompt="Return JSON"
        ),
        selected_option=SimpleNamespace(model_id="approved-model"),
    )
    directory = packager.run_dir("demo")
    packager.save_datasets("demo", [])
    revision = {"model_id": "approved-model", "revision": "a" * 40}
    archive = directory / "model-weights.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("model/adapter/base_revision.json", json.dumps(revision))
    policy = tmp_path / "policy.json"
    policy.write_text(json.dumps({**revision, "compatibility": "fixture arm64", "version": "1"}))
    assert export_state(run, packager, "")[0].state == "unsupported"
    assert export_state(run, packager, str(policy))[0].state == "available"
    status, dmg = export_state(run, packager, str(policy), submit=True)
    assert status.state == "queued"
    assert export_state(run, packager, str(policy), submit=True)[1] == dmg
    assert len(list(directory.glob("mac-export/*/job.json"))) == 1
    (dmg.parent / "status.json").write_text(
        json.dumps({"state": "ready", "size_bytes": 10, "sha256": "a" * 64})
    )
    assert export_state(run, packager, str(policy))[0].state == "failed"
