"""Constants of Pro bought through Apple."""

from datetime import timedelta
from typing import Final

#: The app Apple's signed purchases must name; no other app's purchase unlocks Pro here.
APPLE_BUNDLE_ID: Final = "io.heygaia.gaiamobile"
#: "GAIA Dev", the second app a developer installs, accepted only where dev tools are on.
APPLE_DEV_BUNDLE_ID: Final = "io.heygaia.gaiamobile.dev"
#: The notifications of a purchase Apple took back, which ends the subscription at once.
APPLE_TAKEN_BACK: Final = ("REFUND", "REVOKE")
#: Where a buyer manages what they bought through Apple; on an Apple device it opens Settings.
APPLE_SUBSCRIPTIONS_URL: Final = "https://apps.apple.com/account/subscriptions"
#: Apple stops retrying a notification after about a week. Twice that survives a missed run, and
#: stays inside the 30 days a processed one's claim is kept, so none is applied twice.
APPLE_MISSED_NOTIFICATION_LOOKBACK: Final = timedelta(days=14)
