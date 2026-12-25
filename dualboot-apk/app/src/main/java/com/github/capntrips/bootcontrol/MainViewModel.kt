package com.github.capntrips.bootcontrol

import android.content.Context
import android.util.Log
import android.widget.Toast
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import androidx.navigation.NavHostController
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

class MainViewModel(
    context: Context,
    bootctl: IBootControlService,
    navController: NavHostController,
) : ViewModel() {
    companion object {
        const val TAG: String = "BootControl/MainViewModel"
    }

    val reboot: RebootViewModel

    private val _isRefreshing: MutableStateFlow<Boolean> = MutableStateFlow(false)
    private val _flashProgress: MutableStateFlow<FlashProgress?> = MutableStateFlow(null)
    private lateinit var _uiState: MutableStateFlow<DeviceState>
    private var _error: String? = null

    val isRefreshing: StateFlow<Boolean>
        get() = _isRefreshing.asStateFlow()
    val flashProgress: StateFlow<FlashProgress?>
        get() = _flashProgress.asStateFlow()
    val uiState: StateFlow<DeviceState>
        get() = _uiState.asStateFlow()
    val hasError: Boolean
        get() = _error != null
    val error: String
        get() = _error ?: "Unknown Error"

    init {
        try {
            _uiState = MutableStateFlow(DeviceState(context, bootctl, _isRefreshing))
        } catch (e: Exception) {
            Log.e(TAG, e.message, e)
            _error = e.message
        }
        reboot = RebootViewModel(navController, _isRefreshing)
    }

    private fun launch(block: suspend () -> Unit) {
        viewModelScope.launch(Dispatchers.IO) {
            _isRefreshing.emit(true)
            try {
                block()
            } catch (e: Exception) {
                Log.e(TAG, e.message, e)
                _error = e.message
            }
            _isRefreshing.emit(false)
        }
    }

    fun refresh() {
        launch {
            uiState.value.refresh()
        }
    }

    private fun log(context: Context, message: String, shouldThrow: Boolean = false) {
        viewModelScope.launch(Dispatchers.Main) {
            Toast.makeText(context, message, Toast.LENGTH_SHORT).show()
        }
        Log.d(TAG, message)
        if (shouldThrow) {
            throw Exception(message)
        }
    }

    fun activate(context: Context, slot: SlotState, callback: () -> Unit) {
        launch {
            val slotA = uiState.value.slotA.value
            val slotB = uiState.value.slotB.value
            if (slotA == slot) {
                if (slotA.unbootable) {
                    log(context, context.getString(R.string.target_slot_unbootable), shouldThrow = false)
                    return@launch
                }
                uiState.value.setActiveBootSlot(0)
            } else if (slotB == slot) {
                if (!uiState.value.pipaStatus.value.hasLinuxPartition) {
                    log(context, context.getString(R.string.linux_partition_missing_msg), shouldThrow = false)
                    return@launch
                }
                if (slotB.unbootable) {
                    log(context, context.getString(R.string.target_slot_unbootable), shouldThrow = false)
                    return@launch
                }
                uiState.value.setActiveBootSlot(1)
            } else {
                log(context, "Invalid slot", shouldThrow = true)
            }
            log(context, "slot activated")
            uiState.value.refresh()
            withContext(Dispatchers.Main) {
                callback.invoke()
            }
        }
    }

    fun switchAndReboot(context: Context, targetSlotIndex: Int) {
        launch {
            val target = if (targetSlotIndex == 0) uiState.value.slotA.value else uiState.value.slotB.value
            if (targetSlotIndex == 1 && !uiState.value.pipaStatus.value.hasLinuxPartition) {
                log(context, context.getString(R.string.linux_partition_missing_msg), shouldThrow = false)
                return@launch
            }
            if (target.unbootable) {
                log(context, context.getString(R.string.target_slot_unbootable), shouldThrow = false)
                return@launch
            }
            val ok = uiState.value.setActiveBootSlot(targetSlotIndex)
            if (ok) {
                PipaDualBootHelper.rebootSystem()
            } else {
                log(context, "Failed to switch active slot", shouldThrow = false)
            }
        }
    }

    fun backupBootAndDtbo(context: Context) {
        launch {
            val (ok, msg) = PipaDualBootHelper.backupBootAndDtbo()
            log(context, if (ok) msg else "Backup failed: $msg", shouldThrow = false)
            uiState.value.refresh()
        }
    }

    fun exportRepartitionScript(context: Context, script: String) {
        launch {
            val (_, msg) = PipaDualBootHelper.exportRepartitionScript(script)
            log(context, msg, shouldThrow = false)
        }
    }

    fun applyFirstBootConfig(context: Context, config: PipaProvisionConfig) {
        launch {
            val (_, msg) = PipaDualBootHelper.writeFirstBootConfig(config)
            log(context, msg, shouldThrow = false)
        }
    }

    fun flashFedora(
        context: Context,
        zipPath: String?,
        zipUri: android.net.Uri?,
        clearDtboB: Boolean,
        config: PipaProvisionConfig,
        applyFirstBoot: Boolean
    ) {
        launch {
            val (ok, msg) = PipaDualBootHelper.flashFedoraFromZip(
                context = context,
                zipPath = zipPath,
                zipUri = zipUri,
                clearDtboB = clearDtboB,
                config = config,
                applyFirstBoot = applyFirstBoot,
                onProgress = { progress -> _flashProgress.value = progress }
            )
            log(context, if (ok) msg else "Flash error: $msg", shouldThrow = false)
            _flashProgress.value = null
            uiState.value.refresh()
        }
    }
}
