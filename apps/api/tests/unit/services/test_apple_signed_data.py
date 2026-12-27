"""What Apple signed is read into GAIA's terms, and nothing else is believed."""

from base64 import b64encode
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import UUID

from cryptography import x509
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.serialization import Encoding
import jwt
import pytest

from app.config.deployment import DeploymentKind, baseline_profile
from app.models.apple_purchase_models import AppleNoticeKind
from app.models.payment_models import SubscriptionStatus
from app.services.payments.apple import signed_data
from app.services.payments.apple.account_token import account_token, user_id_of
from app.services.payments.apple.signed_data import (
    AppleSignatureError,
    AppleVerificationUnavailable,
    read_notification,
    read_purchase,
)
from tests.apple_signing import (
    BOUGHT,
    DURING,
    ENDS,
    GRACE_ENDS,
    USER_ID,
    FakeApple,
    local_store,
    ms,
    notice,
    renewal_info,
    transaction,
    trusted_apple,
)


@pytest.fixture
def apple() -> Iterator[FakeApple]:
    with trusted_apple() as trusted:
        yield trusted


class TestAPurchaseFromAPhone:
    def test_is_read_in_gaias_terms(self, apple: FakeApple) -> None:
        purchase = read_purchase(apple.sign(transaction()), DURING)

        assert purchase.model_dump() == {
            "original_transaction_id": "2000000001",
            "transaction_id": "2000000009",
            "product_id": "io.heygaia.gaiamobile.pro.monthly",
            "status": SubscriptionStatus.ACTIVE,
            "account_token": account_token(USER_ID),
            "price_amount": 3399,
            "currency": "USD",
            "quantity": 1,
            "period_start": BOUGHT,
            "period_end": ENDS,
            "is_family_shared": False,
            "is_test": False,
            "signed_at": BOUGHT,
        }

    @pytest.mark.parametrize(
        ("now", "revoked_at", "status"),
        [
            (datetime(2027, 1, 4, 23, 59, 59, tzinfo=UTC), None, SubscriptionStatus.ACTIVE),
            (ENDS, None, SubscriptionStatus.EXPIRED),
            (DURING, ms(DURING), SubscriptionStatus.CANCELLED),
        ],
    )
    def test_its_status_is_what_its_dates_say(
        self, apple: FakeApple, now: datetime, revoked_at: int | None, status: SubscriptionStatus
    ) -> None:
        signed = apple.sign(transaction(revocationDate=revoked_at))
        assert read_purchase(signed, now).status is status

    def test_a_sandbox_purchase_is_marked_a_test(self, apple: FakeApple) -> None:
        assert read_purchase(apple.sign(transaction(environment="Sandbox")), DURING).is_test

    def test_a_sandbox_purchase_is_refused_in_production(self, apple: FakeApple) -> None:
        with patch.object(
            type(signed_data.settings),
            "deployment",
            baseline_profile(DeploymentKind.PRODUCTION),
        ):
            with pytest.raises(AppleSignatureError):
                read_purchase(apple.sign(transaction(environment="Sandbox")), DURING)

    def test_a_production_purchase_still_verifies_in_production(self, apple: FakeApple) -> None:
        with patch.object(
            type(signed_data.settings),
            "deployment",
            baseline_profile(DeploymentKind.PRODUCTION),
        ):
            purchase = read_purchase(apple.sign(transaction()), DURING)
        assert purchase.is_test is False

    def test_a_family_members_share_is_told_apart(self, apple: FakeApple) -> None:
        signed = apple.sign(transaction(inAppOwnershipType="FAMILY_SHARED"))
        assert read_purchase(signed, DURING).is_family_shared

    @pytest.mark.parametrize(
        ("price", "currency", "minor"),
        [(5000000, "JPY", 5000), (10250, "KWD", 10250), (33995, "USD", 3400)],
    )
    def test_the_price_is_in_the_currencys_own_minor_unit(
        self, apple: FakeApple, price: int, currency: str, minor: int
    ) -> None:
        signed = apple.sign(transaction(price=price, currency=currency))
        assert read_purchase(signed, DURING).price_amount == minor

    @pytest.mark.parametrize(
        "field",
        [
            "originalTransactionId",
            "transactionId",
            "productId",
            "currency",
            "price",
            "purchaseDate",
            "expiresDate",
            "signedDate",
        ],
    )
    def test_one_without_a_field_gaia_needs_is_refused_by_name(
        self, apple: FakeApple, field: str
    ) -> None:
        signed = apple.sign({**transaction(), field: None})
        with pytest.raises(ValueError, match=f"no {field}$"):
            read_purchase(signed, DURING)

    def test_a_refunded_one_still_has_to_say_when_it_ran_until(self, apple: FakeApple) -> None:
        signed = apple.sign({**transaction(revocationDate=ms(BOUGHT)), "expiresDate": None})
        with pytest.raises(ValueError, match="no expiresDate$"):
            read_purchase(signed, DURING)


class TestNothingElseIsBelieved:
    def test_a_payload_signed_by_someone_else_is_refused(self, apple: FakeApple) -> None:
        forged = FakeApple().sign(transaction())
        with pytest.raises(AppleSignatureError, match="verification failed"):
            read_purchase(forged, DURING)

    def test_an_altered_payload_is_refused(self, apple: FakeApple) -> None:
        header, _, signature = apple.sign(transaction()).split(".")
        dearer = apple.sign(transaction(expiresDate=ms(datetime(2099, 1, 1, tzinfo=UTC))))
        altered = ".".join((header, dearer.split(".")[1], signature))
        with pytest.raises(AppleSignatureError, match="verification failed"):
            read_purchase(altered, DURING)

    @pytest.mark.parametrize(
        "claims",
        [
            {"bundleId": "com.someone.else"},
            {"bundleId": "io.heygaia.gaiamobile.dev"},
            {"environment": "Xcode"},
            {"environment": "LocalTesting"},
            {"environment": None},
        ],
    )
    def test_another_app_or_environment_is_refused_in_production(
        self, apple: FakeApple, claims: dict[str, object]
    ) -> None:
        profile = baseline_profile(DeploymentKind.PRODUCTION)
        with (
            patch.object(type(signed_data.settings), "deployment", profile),
            pytest.raises(
                AppleSignatureError,
                match="^signed for an app or environment this deployment refuses$",
            ),
        ):
            read_purchase(apple.sign(transaction(**claims)), DURING)

    def test_a_deployment_with_no_app_id_accepts_nothing(self, apple: FakeApple) -> None:
        with (
            patch.object(signed_data.settings, "APPLE_APP_ID", None),
            pytest.raises(
                AppleSignatureError, match="^Apple purchases are not set up on this deployment$"
            ),
        ):
            read_purchase(apple.sign(transaction()), DURING)

    def test_a_notification_for_another_app_id_is_refused(self, apple: FakeApple) -> None:
        with pytest.raises(AppleSignatureError):
            read_notification(notice(apple, "DID_RENEW", appAppleId=1))

    @pytest.mark.parametrize("junk", ["", "not.a.token", "a.b.c"])
    def test_junk_is_refused_not_a_crash(self, junk: str) -> None:
        with (
            trusted_apple(),
            pytest.raises(AppleSignatureError, match="^verification failed: VERIFICATION_FAILURE$"),
        ):
            read_purchase(junk, DURING)

    def test_a_revoked_signing_certificate_is_refused(self, apple: FakeApple) -> None:
        apple.revoked = True
        with pytest.raises(AppleSignatureError):
            read_purchase(apple.sign(transaction()), DURING)

    def test_an_unreachable_revocation_check_says_try_again_not_forged(
        self, apple: FakeApple
    ) -> None:
        apple.is_reachable = False
        with pytest.raises(
            AppleVerificationUnavailable, match="^Apple's certificate check did not answer$"
        ):
            read_purchase(apple.sign(transaction()), DURING)
        with pytest.raises(AppleVerificationUnavailable):
            read_notification(notice(apple, "DID_RENEW"))


class TestApplesLocalTestStore:
    """Xcode's store signs with a certificate of its own; only a developer who names it is told yes."""

    @pytest.mark.parametrize("bundle", ["io.heygaia.gaiamobile", "io.heygaia.gaiamobile.dev"])
    def test_a_purchase_it_signed_counts_as_a_test_where_its_certificate_is_named(
        self, bundle: str
    ) -> None:
        with local_store() as store:
            bought = store.sign(transaction(environment="Xcode", bundleId=bundle))
            purchase = read_purchase(bought, DURING)
        assert (purchase.is_test, purchase.price_amount) == (True, 3399)

    def test_a_notification_carrying_its_purchase_is_read(self) -> None:
        with local_store() as store:
            bought = store.sign(transaction(environment="Xcode"))
            told = notice(
                store,
                "DID_RENEW",
                renewal=renewal_info(environment="Xcode"),
                environment="Xcode",
                signedTransactionInfo=bought,
            )
            read = read_notification(told)
        assert read.purchase is not None and read.purchase.is_test

    @pytest.mark.parametrize("kind", list(DeploymentKind))
    def test_it_is_refused_wherever_no_certificate_is_named(self, kind: DeploymentKind) -> None:
        with (
            trusted_apple(),
            local_store(kind, named=False) as store,
            pytest.raises(AppleSignatureError),
        ):
            read_purchase(store.sign(transaction(environment="Xcode")), DURING)

    @pytest.mark.parametrize("kind", [DeploymentKind.PRODUCTION, DeploymentKind.SELFHOST])
    def test_it_is_refused_outside_development_even_when_its_certificate_is_named(
        self, kind: DeploymentKind
    ) -> None:
        with (
            trusted_apple(),
            local_store(kind) as store,
            pytest.raises(AppleSignatureError),
        ):
            read_purchase(store.sign(transaction(environment="Xcode")), DURING)

    def test_a_certificate_of_another_kind_is_named_as_the_mistake(self) -> None:
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([])
        now = datetime.now(UTC)
        rsa_certificate = (
            x509.CertificateBuilder(name, name, key.public_key(), 1, now, now + timedelta(days=1))
            .sign(key, SHA256())
            .public_bytes(Encoding.DER)
        )
        named = b64encode(rsa_certificate).decode()
        with (
            local_store() as store,
            patch.object(signed_data.settings, "APPLE_LOCAL_STORE_CERTIFICATE", named),
            pytest.raises(
                ValueError,
                match="^APPLE_LOCAL_STORE_CERTIFICATE does not hold an elliptic curve key$",
            ),
        ):
            read_purchase(store.sign(transaction(environment="Xcode")), DURING)

    def test_someone_elses_local_store_is_refused(self) -> None:
        with (
            trusted_apple(),
            local_store(),
            pytest.raises(AppleSignatureError, match="^verification failed: VERIFICATION_FAILURE$"),
        ):
            read_purchase(FakeApple().sign(transaction(environment="Xcode")), DURING)

    def test_a_purchase_someone_else_put_inside_its_notification_is_refused(self) -> None:
        with trusted_apple(), local_store() as store, pytest.raises(AppleSignatureError):
            read_notification(
                notice(
                    store,
                    "DID_RENEW",
                    environment="Xcode",
                    signedTransactionInfo=FakeApple().sign(transaction(environment="Xcode")),
                )
            )

    def test_it_cannot_pass_for_apples_production(self) -> None:
        with trusted_apple(), local_store() as store, pytest.raises(AppleSignatureError):
            read_purchase(store.sign(transaction()), DURING)

    def test_apples_own_purchases_still_verify_beside_it(self) -> None:
        with trusted_apple() as apple, local_store():
            assert not read_purchase(apple.sign(transaction()), DURING).is_test


class TestANotification:
    @pytest.mark.parametrize(
        ("apple_status", "status"),
        [
            (1, SubscriptionStatus.ACTIVE),
            (2, SubscriptionStatus.EXPIRED),
            (3, SubscriptionStatus.ON_HOLD),
            (5, SubscriptionStatus.CANCELLED),
        ],
    )
    def test_the_status_is_apples_whatever_the_notification_is_called(
        self, apple: FakeApple, apple_status: int, status: SubscriptionStatus
    ) -> None:
        read = read_notification(notice(apple, "DID_RENEW", apple_status))
        assert read.purchase is not None
        assert read.purchase.status is status
        assert read.renewal is not None
        assert read.renewal.grace_until is None

    def test_a_grace_period_keeps_pro_and_says_until_when(self, apple: FakeApple) -> None:
        read = read_notification(
            notice(
                apple,
                "DID_FAIL_TO_RENEW",
                4,
                "GRACE_PERIOD",
                renewal_info(gracePeriodExpiresDate=ms(GRACE_ENDS)),
            )
        )
        assert read.purchase is not None
        assert read.purchase.status is SubscriptionStatus.ACTIVE
        assert read.renewal is not None
        assert read.renewal.grace_until == GRACE_ENDS

    @pytest.mark.parametrize(("auto_renew", "will_renew"), [(1, True), (0, False)])
    def test_it_says_whether_and_on_what_it_renews(
        self, apple: FakeApple, auto_renew: int, will_renew: bool
    ) -> None:
        yearly = "io.heygaia.gaiamobile.pro.yearly"
        renewal = renewal_info(autoRenewStatus=auto_renew, autoRenewProductId=yearly)
        read = read_notification(notice(apple, "DID_CHANGE_RENEWAL_PREF", 1, "DOWNGRADE", renewal))
        assert read.renewal is not None
        assert read.renewal.will_renew is will_renew
        assert read.renewal.next_product_id == yearly

    @pytest.mark.parametrize(
        ("kind", "subtype", "event_type", "moment"),
        [
            ("SUBSCRIBED", "INITIAL_BUY", "SUBSCRIBED.INITIAL_BUY", AppleNoticeKind.SUBSCRIBED),
            ("DID_RENEW", None, "DID_RENEW", AppleNoticeKind.RENEWED),
            ("REFUND", None, "REFUND", AppleNoticeKind.OTHER),
            ("SOMETHING_APPLE_ADDS", None, "SOMETHING_APPLE_ADDS", AppleNoticeKind.OTHER),
        ],
    )
    def test_it_is_named_as_apple_named_it(
        self,
        apple: FakeApple,
        kind: str,
        subtype: str | None,
        event_type: str,
        moment: AppleNoticeKind,
    ) -> None:
        read = read_notification(notice(apple, kind, 1, subtype))
        assert (read.event_type, read.kind) == (event_type, moment)
        assert read.notification_id == "002e14d5-51f5-4503-b5a8-c3a1af68eb20"

    def test_apples_own_test_notification_is_about_no_purchase(self, apple: FakeApple) -> None:
        signed = notice(apple, "TEST", signedTransactionInfo=None, signedRenewalInfo=None)
        read = read_notification(signed)
        assert (read.purchase, read.renewal) == (None, None)

    def test_a_purchase_forged_inside_a_real_notification_is_refused(
        self, apple: FakeApple
    ) -> None:
        inner = FakeApple().sign(transaction())
        with pytest.raises(AppleSignatureError):
            read_notification(notice(apple, "DID_RENEW", signedTransactionInfo=inner))

    @pytest.mark.parametrize("field", ["notificationType", "notificationUUID"])
    def test_one_without_its_name_or_id_is_refused_by_name(
        self, apple: FakeApple, field: str
    ) -> None:
        body = jwt.decode(notice(apple, "DID_RENEW"), options={"verify_signature": False})
        with pytest.raises(ValueError, match=f"no {field}$"):
            read_notification(apple.sign({**body, field: None}))

    def test_a_grace_period_without_its_end_is_refused_by_name(self, apple: FakeApple) -> None:
        with pytest.raises(ValueError, match="no gracePeriodExpiresDate$"):
            read_notification(notice(apple, "DID_FAIL_TO_RENEW", 4))


class TestTheAccountToken:
    def test_names_the_buyer_both_ways(self) -> None:
        assert user_id_of(account_token(USER_ID)) == USER_ID
        # Apple may hand it back in capitals.
        assert user_id_of(UUID(str(account_token(USER_ID)).upper())) == USER_ID

    def test_is_a_custom_version_uuid(self) -> None:
        assert account_token(USER_ID).version == 8

    def test_a_uuid_gaia_did_not_make_names_nobody(self) -> None:
        assert user_id_of(UUID("7e3fb20b-4cdb-47cc-936d-99d65f608138")) is None

    def test_something_that_is_no_user_id_gets_no_token(self) -> None:
        with pytest.raises(ValueError, match="^an Apple account token needs a GAIA user id$"):
            account_token("someone@example.com")


def test_the_root_gaia_trusts_is_apples_own() -> None:
    (root,) = signed_data._root_certificates()
    fingerprint = x509.load_der_x509_certificate(root).fingerprint(SHA256()).hex()
    # Published at apple.com/certificateauthority as Apple Root CA - G3.
    assert fingerprint == "63343abfb89a6a03ebb57e9b3f5fa7be7c4f5c756f3017b3a8c488c3653e9179"
