"""The turn detector's model files ship in the image, so no volume may cover them."""

from pathlib import Path, PurePosixPath

import yaml

REPO = Path(__file__).parents[3]
MODEL_CACHE = PurePosixPath("/home/appuser/.cache/huggingface")


def test_no_volume_hides_the_models_in_the_image() -> None:
    compose = yaml.safe_load((REPO / "infra/docker/docker-compose.yml").read_text())
    mounts = compose["services"]["voice-agent-worker"].get("volumes", [])
    targets = [PurePosixPath(mount.split(":")[1]) for mount in mounts]

    assert not [t for t in targets if t == MODEL_CACHE or t in MODEL_CACHE.parents]
