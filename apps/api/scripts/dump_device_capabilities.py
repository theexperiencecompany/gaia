"""Print the Android bridge capability catalog shared with the Android app.

`mise android:capabilities` writes it to
`apps/android-bridge/core/src/main/resources/device-capabilities.generated.json`;
CI's `device-capabilities` check fails when the generated file drifts from
`libs/shared/py/device/capabilities.py`.
"""

import json

from shared.py.device.capabilities import dump_capabilities_payload

if __name__ == "__main__":
    print(json.dumps(dump_capabilities_payload(), indent=2))
