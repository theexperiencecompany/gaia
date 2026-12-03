package io.heygaia.bridge.app

import io.heygaia.bridge.core.TunnelState
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/** Process-wide tunnel state the UI observes and the service publishes. */
object BridgeRuntime {
    private val mutableTunnel = MutableStateFlow<TunnelState>(TunnelState.Disconnected)
    val tunnel: StateFlow<TunnelState> = mutableTunnel.asStateFlow()

    fun setTunnel(state: TunnelState) {
        mutableTunnel.value = state
    }
}
