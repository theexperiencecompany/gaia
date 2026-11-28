"""The self-host call image: what its install container runs as root before the image is committed."""

from app.constants.connectors import CONNECTOR_DOCKER_USER
from app.constants.sandbox import SANDBOX_USER_HOME
from app.models.connector_models import InstallPackage, PackageManager
from app.services.connectors.docker_runner import _image_script, connector_image

_PIP = InstallPackage(manager=PackageManager.PIP, name="httpie", version="3.2.4")


def test_the_image_gives_the_call_uid_a_passwd_entry_with_the_runner_home() -> None:
    uid, gid = CONNECTOR_DOCKER_USER.split(":")

    assert f"useradd --uid {uid} --gid {gid} --home-dir {SANDBOX_USER_HOME}" in _image_script(())


def test_a_different_package_set_runs_in_a_different_image() -> None:
    assert connector_image(()) != connector_image((_PIP,))
    assert connector_image((_PIP,)) == connector_image((_PIP,))
