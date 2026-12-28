"""Resolve high-level file references into Composio file uploads.

Composio's file-accepting tools (Gmail compose today, any future toolkit
with the same {name, mimetype, s3key} attachment) take a file already
uploaded to Composio's store, not raw bytes. This module turns a reference
into that shape:

- workspace_path — a file in the session workspace, read from the host
  JuiceFS mount and uploaded to Composio.
- url — any publicly fetchable URL (e.g. a Google Drive download link);
  Composio fetches it from this process, so it passes our SSRF guard first.
- raw bytes — via upload_bytes_sync for the REST multipart path.

Resolution is all-or-nothing: if any reference fails, we raise so the caller
fails the whole action loudly instead of proceeding with a file missing.
"""

from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from composio.core.models._files import FileUploadable

from app.constants.email import (
    EMAIL_ATTACHMENT_FAIL_FIX,
    EMAIL_ATTACHMENT_FAIL_LOG,
    EMAIL_ATTACHMENT_FAIL_WHY,
)
from app.models.mail_models import AttachmentReference, ComposioAttachment
from app.services.remembered_files import require_open_to_current_run
from app.services.storage.juicefs import open_user_file, to_workspace_relative_path
from app.utils.errors import AppError
from app.utils.url_safety import assert_public_http_url_sync
from shared.py.wide_events import log


def upload_file_reference(
    ref: AttachmentReference, *, user_id: str, tool: str, toolkit: str
) -> FileUploadable:
    """Upload one file reference to Composio's store for any toolkit's use.

    General capability, not email-specific: tool/toolkit name the invoking
    Composio tool so uploads are attributed correctly (Gmail today, Outlook/Slack
    or any file-accepting tool tomorrow).
    """
    # Imported lazily: the Composio hook package auto-imports this module, and
    # composio_service imports that package, so a module-level import here would
    # form a cycle.
    from app.services.composio.composio_service import (  # noqa: PLC0415 -- lazy: avoids an import cycle
        get_composio_service,
    )

    client = get_composio_service().composio.client
    if ref.workspace_path:
        rel = to_workspace_relative_path(ref.workspace_path)
        require_open_to_current_run(user_id, rel)
        # Composio opens a file by its name, so it gets a private copy of the one we opened.
        # That one is in the user's own folder, so Composio's denylist/allowlist for untrusted
        # paths is redundant.
        with open_user_file(user_id, rel) as original, TemporaryDirectory() as private:
            copy = Path(private) / Path(rel).name
            with copy.open("wb") as handle:
                shutil.copyfileobj(original, handle)
            return FileUploadable.from_path(
                client=client,
                file=str(copy),
                tool=tool,
                toolkit=toolkit,
                sensitive_file_upload_protection=False,
                file_upload_allowlist=None,
            )
    # ``url`` is guaranteed present here by AttachmentReference's validator; the
    # ``or ""`` only satisfies the type checker and is therefore unreachable.
    url = ref.url or ""  # pragma: no mutate
    # Model-supplied URL fetched by Composio with no policy of its own: without
    # this SSRF guard, "attach http://169.254.169.254/..." exfiltrates instance
    # metadata. Composio refuses redirects, so one pre-flight check covers the fetch.
    assert_public_http_url_sync(url)
    return FileUploadable.from_url(client=client, url=url, tool=tool, toolkit=toolkit)


def resolve_attachments_sync(
    user_id: str,
    references: list[AttachmentReference],
    *,
    tool: str,
    toolkit: str,
) -> list[ComposioAttachment]:
    """Upload each referenced file to Composio and return the attachment objects.

    Raises AppError if any reference cannot be resolved (all-or-nothing).
    """
    resolved: list[ComposioAttachment] = []
    for index, ref in enumerate(references):
        try:
            uploaded = upload_file_reference(ref, user_id=user_id, tool=tool, toolkit=toolkit)
        except Exception as exc:
            # label never falls back to url: a Drive link is presigned and this
            # message reaches the model/conversation, while the raw URL stays on
            # the wide event. exc is safe to quote — both sanitize the URL already.
            label = ref.name or ref.workspace_path or f"file {index + 1}"
            log.error(
                EMAIL_ATTACHMENT_FAIL_LOG,
                error=str(exc),
                user_id=user_id,
                source=ref.workspace_path or ref.url,
            )  # pragma: no mutate
            message = f"Could not attach '{label}': {exc}"  # pragma: no mutate
            raise AppError(
                message=message,
                why=EMAIL_ATTACHMENT_FAIL_WHY,
                fix=EMAIL_ATTACHMENT_FAIL_FIX,
                status_code=400,
            ) from exc
        resolved.append(
            {
                "name": ref.name or uploaded.name,
                "mimetype": uploaded.mimetype,
                "s3key": uploaded.s3key,
            }
        )
    return resolved


def upload_bytes_sync(
    content: bytes,
    filename: str,
    mimetype: str | None,
    *,
    tool: str,
    toolkit: str,
) -> ComposioAttachment:
    """Upload raw bytes (e.g. a multipart upload) to Composio and return the attachment.

    Used by the REST send path, where the file arrives as bytes rather than a
    workspace path or URL. Composio's private _upload_bytes_to_s3 is imported
    here rather than at module scope, so a Composio release that moves it
    breaks only this path, not the whole API's boot.
    """
    # Lazy imports: see upload_file_reference for the cycle the first one avoids.
    from composio.core.models._files import (  # noqa: PLC0415 -- lazy: scopes a private-API break to this path
        _upload_bytes_to_s3,
    )

    from app.services.composio.composio_service import (  # noqa: PLC0415 -- lazy: avoids an import cycle
        get_composio_service,
    )

    resolved_mimetype = mimetype or "application/octet-stream"
    s3key = _upload_bytes_to_s3(
        client=get_composio_service().composio.client,
        filename=filename,
        content=content,
        mimetype=resolved_mimetype,
        tool=tool,
        toolkit=toolkit,
    )
    return {"name": filename, "mimetype": resolved_mimetype, "s3key": s3key}
