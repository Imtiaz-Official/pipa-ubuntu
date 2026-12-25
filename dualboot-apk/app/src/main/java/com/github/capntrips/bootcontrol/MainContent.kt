package com.github.capntrips.bootcontrol

import android.os.Build
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Shape
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.navigation.NavController
import kotlinx.coroutines.flow.StateFlow

@Composable
fun ColumnScope.MainContent(
    viewModel: MainViewModel,
    navController: NavController,
) {
    val isRefreshing by viewModel.isRefreshing.collectAsState()
    val uiState by viewModel.uiState.collectAsState()
    val pipaStatus by uiState.pipaStatus.collectAsState()
    val context = LocalContext.current
    DataCard (title = stringResource(R.string.device)) {
        DataRow(
            label = stringResource(R.string.model),
            value = "${Build.MODEL} (${Build.DEVICE})"
        )
        DataRow(
            label = stringResource(R.string.build_number),
            value = Build.ID
        )
        DataRow(
            label = stringResource(R.string.hal_version),
            value = uiState.halInfo
        )
        DataRow(
            label = stringResource(R.string.slot_suffix),
            value = uiState.slotSuffix
        )
    }
    Spacer(Modifier.height(16.dp))
    DataCard(title = stringResource(R.string.dualboot_status)) {
        HasStatusDataRow(
            label = stringResource(R.string.linux_partition),
            value = if (pipaStatus.hasLinuxPartition) "${stringResource(R.string.ready)} (${pipaStatus.linuxSizeGiB})" else stringResource(R.string.missing),
            hasStatus = pipaStatus.hasLinuxPartition
        )
        HasStatusDataRow(
            label = stringResource(R.string.esp_partition),
            value = stringResource(if (pipaStatus.hasEspPartition) R.string.present else R.string.none),
            hasStatus = pipaStatus.hasEspPartition
        )
        HasStatusDataRow(
            label = stringResource(R.string.backup_status),
            value = stringResource(if (pipaStatus.hasBackup) R.string.saved else R.string.none),
            hasStatus = pipaStatus.hasBackup
        )
        Spacer(Modifier.height(12.dp))
        OutlinedButton(
            modifier = Modifier.fillMaxWidth(),
            shape = RoundedCornerShape(4.dp),
            enabled = !isRefreshing,
            onClick = { viewModel.backupBootAndDtbo(context) }
        ) {
            Text(stringResource(R.string.backup_boot))
        }
        Spacer(Modifier.height(8.dp))
        Button(
            modifier = Modifier.fillMaxWidth(),
            shape = RoundedCornerShape(4.dp),
            enabled = !isRefreshing,
            onClick = { navController.navigate("fedora_setup") }
        ) {
            Text(stringResource(R.string.open_fedora_setup))
        }
    }
    Spacer(Modifier.height(16.dp))
    SlotCard(
        title = stringResource(if (uiState.slotSuffix == "_b") R.string.slot_a_linux else R.string.slot_a),
        viewModel=viewModel,
        navController=navController,
        slotStateFlow = uiState.slotA,
        isActive = uiState.slotSuffix == "_a",
        initialized = uiState.initialized,
        halVersion = uiState.halVersion,
    )
    Spacer(Modifier.height(16.dp))
    SlotCard(
        title = stringResource(if (uiState.slotSuffix == "_b") R.string.slot_b_android else R.string.slot_b),
        viewModel=viewModel,
        navController=navController,
        slotStateFlow = uiState.slotB,
        isActive = uiState.slotSuffix == "_b",
        initialized = uiState.initialized,
        halVersion = uiState.halVersion,
    )
    Spacer(Modifier.height(16.dp))
    AnimatedVisibility(
        !isRefreshing && uiState.initialized,
        enter = fadeIn(),
        exit = fadeOut(),
    ) {
        Column(modifier = Modifier.fillMaxWidth()) {
            val targetSlot = if (uiState.slotSuffix == "_a") 1 else 0
            Button(
                modifier = Modifier.fillMaxWidth(),
                shape = RoundedCornerShape(4.dp),
                onClick = { viewModel.switchAndReboot(context, targetSlot) }
            ) {
                Text("${stringResource(R.string.switch_reboot_fedora)} (${pipaStatus.inactiveSlotLabel})")
            }
            Spacer(Modifier.height(8.dp))
            OutlinedButton(
                modifier = Modifier
                    .fillMaxWidth(),
                shape = RoundedCornerShape(4.dp),
                onClick = { navController.navigate("reboot") }
            ) {
                Text(stringResource(R.string.reboot))
            }
        }
    }
}

@Composable
fun SlotCard(
    title: String,
    viewModel: MainViewModel,
    navController: NavController,
    slotStateFlow: StateFlow<SlotState>,
    isActive: Boolean,
    initialized: Boolean,
    halVersion: BootControlVersion,
) {
    // TODO: hoist state?
    val slot by slotStateFlow.collectAsState()
    val isRefreshing by viewModel.isRefreshing.collectAsState()
    DataCard (
        title = title,
        button = {
            AnimatedVisibility(
                initialized && !isRefreshing && if (halVersion >= BootControlVersion.BOOTCTL_V1_2) !slot.active else !isActive,
                enter = fadeIn(),
                exit = fadeOut(),
            ) {
                ActivateButton(viewModel, slot, navController)
            }
        }
    ) {
        AnimatedVisibility(initialized) {
            Column {
                HasStatusDataRow(
                    label = stringResource(R.string.unbootable),
                    value = stringResource(if (slot.unbootable) R.string.yes else R.string.no),
                    hasStatus = !slot.unbootable
                )
                HasStatusDataRow(
                    label = stringResource(R.string.successful),
                    value = stringResource(if (slot.successful) R.string.yes else R.string.no),
                    hasStatus = slot.successful
                )
                if (halVersion >= BootControlVersion.BOOTCTL_V1_2) {
                    HasStatusDataRow(
                        label = stringResource(R.string.active),
                        value = stringResource(if (slot.active) R.string.yes else R.string.no),
                        hasStatus = if (isActive) slot.active else !slot.active
                    )
                }
            }
        }
    }
}

@Composable
fun ActivateButton(
    viewModel: MainViewModel,
    slot: SlotState,
    navController: NavController,
) {
    val context = LocalContext.current
    Button(
        modifier = Modifier.padding(0.dp),
        shape = RoundedCornerShape(4.0.dp),
        onClick = { viewModel.activate(context, slot) { navController.navigate("reboot") } }
    ) {
        Text(stringResource(R.string.activate))
    }
}

@Composable
fun DataCard(
    title: String,
    button: @Composable (() -> Unit)? = null,
    content: @Composable (ColumnScope.() -> Unit)
) {
    Card {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(0.dp),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically
        ) {
            Text(
                modifier = Modifier.padding(0.dp, 9.dp, 8.dp, 9.dp),
                text = title,
                color = MaterialTheme.colorScheme.primary,
                style = MaterialTheme.typography.titleLarge
            )
            if (button != null) {
                button()
            }
        }
        Spacer(Modifier.height(10.dp))
        content()
    }
}

// TODO: Remove when card is supported in material3: https://m3.material.io/components/cards/implementation/android
@Composable
fun Card(
    shape: Shape = RoundedCornerShape(4.dp),
    backgroundColor: Color = MaterialTheme.colorScheme.surface,
    contentColor: Color = MaterialTheme.colorScheme.onSurface,
    border: BorderStroke? = null,
    tonalElevation: Dp = 2.dp,
    shadowElevation: Dp = 1.dp,
    content: @Composable ColumnScope.() -> Unit
) {
    Surface(
        shape = shape,
        color = backgroundColor,
        contentColor = contentColor,
        tonalElevation = tonalElevation,
        shadowElevation = shadowElevation,
        border = border
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(18.dp, (13.788).dp, 18.dp, 18.dp),
            content = content
        )
    }
}

@Composable
fun DataRow(
    label: String,
    value: String,
    valueColor: Color = Color.Unspecified,
    valueStyle: TextStyle = MaterialTheme.typography.titleSmall
) {
    Row {
        Text(
            modifier = Modifier.alignByBaseline(),
            text = label,
            style = MaterialTheme.typography.labelMedium
        )
        Spacer(Modifier.width(8.dp))
        SelectionContainer(Modifier.alignByBaseline()) {
            Text(
                modifier = Modifier.alignByBaseline(),
                text = value,
                color = valueColor,
                style = valueStyle
            )
        }
    }
}

@Composable
fun HasStatusDataRow(
    label: String,
    value: String,
    hasStatus: Boolean
) {
    DataRow(
        label = label,
        value = value,
        valueColor = if (hasStatus) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.error
    )
}
