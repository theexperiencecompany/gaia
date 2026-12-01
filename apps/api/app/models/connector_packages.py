"""What a connector's runner installs before a call: pinned packages, checksummed binaries, scripts."""

from enum import StrEnum
import re
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.constants.connectors import HTTPS_PREFIX, MAX_INSTALL_COMMAND_CHARS, MAX_INSTALL_COMMANDS

_PINNED_VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.+_-]{0,63}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class PackageManager(StrEnum):
    NPM = "npm"
    PIP = "pip"
    BINARY = "binary"
    APT = "apt"
    # Shell commands of a drafted connector's own; a catalog connector never installs this way.
    SCRIPT = "script"


class CpuArch(StrEnum):
    AMD64 = "amd64"
    ARM64 = "arm64"


class InstallPackage(BaseModel):
    """One pinned package the runner installs before the call; a binary is checksummed.

    A catalog npm or pip package also installs from a hashed lock of its transitive dependencies.
    A drafted connector's package has no lock: only its top-level version is pinned. A script
    is a drafted connector's own shell commands, for a tool no package manager installs.
    """

    model_config = ConfigDict(extra="forbid")

    manager: PackageManager
    name: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9@/._-]+$")
    version: str = Field(
        description="Exact version; ranges are refused. Script: the version its commands install"
    )
    url: str | None = Field(default=None, description="Binary: https URL of the archive or file")
    sha256: str | None = Field(default=None, description="Binary: SHA-256 of the downloaded file")
    archive_member: str | None = Field(
        default=None,
        description="Binary inside a .tar.gz/.zip: path of the executable within it",
        pattern=r"^[A-Za-z0-9._/-]+$",
    )
    arch: CpuArch | None = Field(
        default=None,
        description="Binary: the CPU it is built for; list one package per arch (cloud is amd64)",
    )
    commands: list[Annotated[str, Field(min_length=1, max_length=MAX_INSTALL_COMMAND_CHARS)]] = (
        Field(
            default_factory=list,
            max_length=MAX_INSTALL_COMMANDS,
            description=(
                "Script: bash lines run in order as root, with the network open and no "
                "credential present; they must leave the tool on PATH for every user"
            ),
        )
    )

    @field_validator("version")
    @classmethod
    def _pinned(cls, value: str) -> str:
        if not _PINNED_VERSION_RE.fullmatch(value) or value.lower() == "latest":
            raise ValueError(f"version must be one exact version, got {value!r}")
        return value

    @model_validator(mode="after")
    def _binary_is_verifiable(self) -> Self:
        if self.manager is PackageManager.BINARY:
            if not self.url or not self.url.startswith(HTTPS_PREFIX):
                raise ValueError("a binary package needs an https url")
            if not self.sha256 or not _SHA256_RE.fullmatch(self.sha256):
                raise ValueError("a binary package needs its lowercase hex sha256")
        elif self.url or self.sha256 or self.archive_member or self.arch:
            raise ValueError("url, sha256 and archive_member apply to binary packages only")
        if self.manager is PackageManager.SCRIPT:
            if not self.commands or any("\0" in command for command in self.commands):
                raise ValueError("a script package needs its commands, free of NUL bytes")
        elif self.commands:
            raise ValueError("commands apply to script packages only")
        return self
