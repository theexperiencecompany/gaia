package io.heygaia.bridge.app.tile

import android.service.quicksettings.Tile
import android.service.quicksettings.TileService
import io.heygaia.bridge.app.storage.BridgeCredentials
import io.heygaia.bridge.app.service.BridgeService

/** Quick-settings kill switch: off stops the tunnel and blocks reconnect until on. */
class BridgeTileService : TileService() {
    override fun onStartListening() {
        super.onStartListening()
        render()
    }

    override fun onClick() {
        super.onClick()
        val credentials = BridgeCredentials.get(this)
        if (credentials.enabled) {
            credentials.enabled = false
            BridgeService.stop(this)
        } else if (credentials.isPaired) {
            credentials.enabled = true
            BridgeService.start(this)
        }
        render()
    }

    private fun render() {
        val credentials = BridgeCredentials.get(this)
        val tile = qsTile ?: return
        tile.state = if (credentials.enabled && credentials.isPaired) Tile.STATE_ACTIVE else Tile.STATE_INACTIVE
        tile.subtitle = when {
            !credentials.isPaired -> "Not paired"
            credentials.enabled -> "On"
            else -> "Off"
        }
        tile.updateTile()
    }
}
