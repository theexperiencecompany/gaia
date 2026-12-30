"""LinkedIn utility functions for API operations.

These helpers wrap LinkedIn REST/v2 calls behind Composio's proxy. Composio
attaches the user's OAuth token server-side; callers only supply user_id.

Binary uploads (images, documents) use the proxy's binary_body={"url": ...}
shape: Composio fetches the source URL and forwards the bytes to LinkedIn's
upload endpoint with the authenticated headers.
"""

from app.constants.log_tags import LogTag
from app.models.composio_schemas.linkedin import (
    LinkedInInitializeUploadResponse,
    LinkedInUserInfo,
)
from app.services.composio.proxy_client import ProxyRequest, proxy_request_sync
from shared.py.wide_events import log

LINKEDIN_API_BASE = "https://api.linkedin.com/v2"
LINKEDIN_REST_BASE = "https://api.linkedin.com/rest"
# LinkedIn refuses every call of a version about a year after its month.
LINKEDIN_VERSION = "202611"
LINKEDIN_TOOLKIT = "LINKEDIN"


def restli_headers() -> dict[str, str]:
    """Build the headers every call on LinkedIn's REST base carries."""
    return {
        "Content-Type": "application/json",
        "X-Restli-Protocol-Version": "2.0.0",
        "LinkedIn-Version": LINKEDIN_VERSION,
    }


def get_author_urn(user_id: str, organization_id: str | None = None) -> str:
    """Get the author URN (person or organization)."""
    log.set(operation="get_author_urn", organization_id=organization_id)
    if organization_id:
        if organization_id.startswith("urn:li:organization:"):
            return organization_id
        return f"urn:li:organization:{organization_id}"

    try:
        info = LinkedInUserInfo.model_validate(
            proxy_request_sync(
                ProxyRequest(
                    user_id=user_id,
                    toolkit=LINKEDIN_TOOLKIT,
                    endpoint=f"{LINKEDIN_API_BASE}/userinfo",
                    method="GET",
                )
            )
            or {}
        )
        if info.sub:
            return f"urn:li:person:{info.sub}"
    except Exception as e:
        log.error(
            f"{LogTag.INTEGRATION} Error getting user info",
            error=str(e),
            error_type=type(e).__name__,
            user_id=user_id,
        )

    raise ValueError("Could not determine author URN")


def upload_image_from_url(
    user_id: str,
    image_url: str,
    author_urn: str,
) -> str | None:
    """Initialize a LinkedIn image upload and stream the source URL into it.

    Returns the LinkedIn image URN on success, or None on failure.
    """
    log.set(operation="upload_image", image_url=image_url, author_urn=author_urn)

    try:
        init_result = LinkedInInitializeUploadResponse.model_validate(
            proxy_request_sync(
                ProxyRequest(
                    user_id=user_id,
                    toolkit=LINKEDIN_TOOLKIT,
                    endpoint=f"{LINKEDIN_REST_BASE}/images?action=initializeUpload",
                    method="POST",
                    body={"initializeUploadRequest": {"owner": author_urn}},
                    headers=restli_headers(),
                )
            )
            or {}
        )

        upload_url = init_result.value.upload_url if init_result.value else None
        image_urn = init_result.value.image if init_result.value else None

        if not upload_url or not image_urn:
            log.error(f"{LogTag.INTEGRATION} Failed to get upload URL from LinkedIn")
            return None

        proxy_request_sync(
            ProxyRequest(
                user_id=user_id,
                toolkit=LINKEDIN_TOOLKIT,
                endpoint=upload_url,
                method="PUT",
                binary_body={"url": image_url},
            )
        )
        return image_urn

    except Exception as e:
        log.error(
            f"{LogTag.INTEGRATION} Error uploading image",
            error=str(e),
            error_type=type(e).__name__,
            user_id=user_id,
        )
        return None


def upload_document_from_url(
    user_id: str,
    document_url: str,
    author_urn: str,
) -> str | None:
    """Initialize a LinkedIn document upload and stream the source URL into it.

    Returns the LinkedIn document URN on success, or None on failure.
    """
    log.set(operation="upload_document", document_url=document_url, author_urn=author_urn)

    try:
        init_result = LinkedInInitializeUploadResponse.model_validate(
            proxy_request_sync(
                ProxyRequest(
                    user_id=user_id,
                    toolkit=LINKEDIN_TOOLKIT,
                    endpoint=f"{LINKEDIN_REST_BASE}/documents?action=initializeUpload",
                    method="POST",
                    body={"initializeUploadRequest": {"owner": author_urn}},
                    headers=restli_headers(),
                )
            )
            or {}
        )

        upload_url = init_result.value.upload_url if init_result.value else None
        document_urn = init_result.value.document if init_result.value else None

        if not upload_url or not document_urn:
            log.error(f"{LogTag.INTEGRATION} Failed to get upload URL from LinkedIn")
            return None

        proxy_request_sync(
            ProxyRequest(
                user_id=user_id,
                toolkit=LINKEDIN_TOOLKIT,
                endpoint=upload_url,
                method="PUT",
                binary_body={"url": document_url},
            )
        )
        return document_urn

    except Exception as e:
        log.error(
            f"{LogTag.INTEGRATION} Error uploading document",
            error=str(e),
            error_type=type(e).__name__,
            user_id=user_id,
        )
        return None
