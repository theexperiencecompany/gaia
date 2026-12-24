"""A stand-in for Apple: its own certificate chain, and the revocation service that vouches for it.

Payloads it signs go through the real verifier unchanged; only the root GAIA trusts and the
network answer about revocation are swapped.
"""

from base64 import b64encode
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

from cryptography import x509
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.serialization import Encoding
from cryptography.x509 import ocsp
from cryptography.x509.oid import AuthorityInformationAccessOID, NameOID
import jwt

from app.config.deployment import DeploymentKind, baseline_profile
from app.services.payments.apple import signed_data
from app.services.payments.apple.account_token import account_token

APP_ID = 6700000001
_SIGNING_MARK = x509.ObjectIdentifier("1.2.840.113635.100.6.11.1")
_INTERMEDIATE_MARK = x509.ObjectIdentifier("1.2.840.113635.100.6.2.1")
_ASN1_NULL = b"\x05\x00"


class _Authority:
    """One certificate and its key, able to issue the next one down."""

    def __init__(self, name: str, issuer: "_Authority | None", mark: x509.ObjectIdentifier | None):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
        parent = issuer or self
        is_ca = mark != _SIGNING_MARK
        now = datetime.now(UTC)
        builder = (
            x509.CertificateBuilder()
            .subject_name(self.name)
            .issuer_name(parent.name)
            .public_key(self.key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=30))
            .not_valid_after(now + timedelta(days=30))
            .add_extension(x509.BasicConstraints(ca=is_ca, path_length=None), critical=True)
            .add_extension(
                x509.KeyUsage(not is_ca, False, False, False, False, is_ca, is_ca, False, False),
                critical=True,
            )
            .add_extension(
                x509.SubjectKeyIdentifier.from_public_key(self.key.public_key()), critical=False
            )
            .add_extension(
                x509.AuthorityKeyIdentifier.from_issuer_public_key(parent.key.public_key()),
                critical=False,
            )
            .add_extension(
                x509.AuthorityInformationAccess(
                    [
                        x509.AccessDescription(
                            AuthorityInformationAccessOID.OCSP,
                            x509.UniformResourceIdentifier("http://ocsp.test"),
                        )
                    ]
                ),
                critical=False,
            )
        )
        if mark is not None:
            builder = builder.add_extension(
                x509.UnrecognizedExtension(mark, _ASN1_NULL), critical=False
            )
        self.certificate = builder.sign(parent.key, SHA256())


class FakeApple:
    """Signs as Apple does, with a chain of its own."""

    def __init__(self) -> None:
        self.root = _Authority("Root", None, None)
        self.intermediate = _Authority("Intermediate", self.root, _INTERMEDIATE_MARK)
        self.leaf = _Authority("Leaf", self.intermediate, _SIGNING_MARK)
        self.revoked = False
        self.is_reachable = True

    def sign(self, payload: dict[str, object]) -> str:
        chain = [
            b64encode(authority.certificate.public_bytes(Encoding.DER)).decode()
            for authority in (self.leaf, self.intermediate, self.root)
        ]
        return jwt.encode(payload, self.leaf.key, algorithm="ES256", headers={"x5c": chain})

    def answer_revocation(self, _url: str, *, data: bytes, **_: object) -> MagicMock:
        """Answer the verifier's question about one certificate, as Apple's service would."""
        if not self.is_reachable:
            raise OSError("no route to Apple")
        serial = ocsp.load_der_ocsp_request(data).serial_number
        about, issuer = next(
            (certificate, above)
            for certificate, above in (
                (self.leaf, self.intermediate),
                (self.intermediate, self.root),
            )
            if certificate.certificate.serial_number == serial
        )
        now = datetime.now(UTC)
        response = (
            ocsp.OCSPResponseBuilder()
            .add_response(
                about.certificate,
                issuer.certificate,
                SHA256(),
                ocsp.OCSPCertStatus.REVOKED if self.revoked else ocsp.OCSPCertStatus.GOOD,
                now - timedelta(minutes=1),
                now + timedelta(days=1),
                now - timedelta(minutes=2) if self.revoked else None,
                None,
            )
            .responder_id(ocsp.OCSPResponderEncoding.HASH, issuer.certificate)
            .sign(issuer.key, SHA256())
        )
        return MagicMock(status_code=200, content=response.public_bytes(Encoding.DER))


@contextmanager
def trusted_apple() -> Generator[FakeApple]:
    """Make a fresh FakeApple the Apple this process trusts."""
    apple = FakeApple()
    signed_data._verifier.cache_clear()
    root = apple.root.certificate.public_bytes(Encoding.DER)
    with (
        patch.object(signed_data, "_root_certificates", return_value=[root]),
        patch("appstoreserverlibrary.signed_data_verifier.requests.post", apple.answer_revocation),
        patch.object(signed_data.settings, "APPLE_APP_ID", APP_ID),
    ):
        yield apple
    signed_data._verifier.cache_clear()


@contextmanager
def local_store(
    kind: DeploymentKind = DeploymentKind.DEVELOPMENT, *, named: bool = True
) -> Generator[FakeApple]:
    """Stand in for Xcode's local store on a deployment of kind; named puts its certificate in the settings."""
    store = FakeApple()
    certificate = b64encode(store.leaf.certificate.public_bytes(Encoding.DER)).decode()
    with (
        patch.object(type(signed_data.settings), "deployment", baseline_profile(kind)),
        patch.object(
            signed_data.settings, "APPLE_LOCAL_STORE_CERTIFICATE", certificate if named else None
        ),
        patch.object(signed_data.settings, "APPLE_APP_ID", APP_ID),
    ):
        yield store


USER_ID = "6812f0b3c9a14e2b7d5a91cc"
BOUGHT = datetime(2026, 12, 5, tzinfo=UTC)
ENDS = datetime(2027, 1, 5, tzinfo=UTC)
GRACE_ENDS = datetime(2027, 1, 8, tzinfo=UTC)
DURING = datetime(2026, 12, 20, tzinfo=UTC)


def ms(at: datetime) -> int:
    return int(at.timestamp() * 1000)


def transaction(**overrides: object) -> dict[str, object]:
    return {
        "originalTransactionId": "2000000001",
        "transactionId": "2000000009",
        "bundleId": "io.heygaia.gaiamobile",
        "productId": "io.heygaia.gaiamobile.pro.monthly",
        "purchaseDate": ms(BOUGHT),
        "expiresDate": ms(ENDS),
        "inAppOwnershipType": "PURCHASED",
        "appAccountToken": str(account_token(USER_ID)),
        "environment": "Production",
        "price": 33990,
        "currency": "USD",
        "signedDate": ms(BOUGHT),
        **overrides,
    }


def renewal_info(**overrides: object) -> dict[str, object]:
    return {
        "originalTransactionId": "2000000001",
        "autoRenewProductId": "io.heygaia.gaiamobile.pro.monthly",
        "productId": "io.heygaia.gaiamobile.pro.monthly",
        "autoRenewStatus": 1,
        "environment": "Production",
        "signedDate": ms(BOUGHT),
        **overrides,
    }


def notice(
    apple: FakeApple,
    kind: str,
    status: int = 1,
    subtype: str | None = None,
    renewal: dict[str, object] | None = None,
    uuid: str = "002e14d5-51f5-4503-b5a8-c3a1af68eb20",
    **data: object,
) -> str:
    return apple.sign(
        {
            "notificationType": kind,
            **({"subtype": subtype} if subtype else {}),
            "notificationUUID": uuid,
            "version": "2.0",
            "signedDate": ms(BOUGHT),
            "data": {
                "environment": "Production",
                "appAppleId": APP_ID,
                "bundleId": "io.heygaia.gaiamobile",
                "status": status,
                "signedTransactionInfo": apple.sign(transaction()),
                "signedRenewalInfo": apple.sign(renewal or renewal_info()),
                **data,
            },
        }
    )
