package com.github.capntrips.bootcontrol

import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.ExperimentalAnimationApi
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material.ExperimentalMaterialApi
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Checkbox
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Slider
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import kotlin.math.roundToInt

@ExperimentalMaterialApi
@ExperimentalAnimationApi
@Composable
fun ColumnScope.FedoraSetupContent(viewModel: MainViewModel) {
    val context = LocalContext.current
    val clipboard = LocalClipboardManager.current
    val uiState by viewModel.uiState.collectAsState()
    val pipaStatus by uiState.pipaStatus.collectAsState()
    val isRefreshing by viewModel.isRefreshing.collectAsState()
    val flashProgress by viewModel.flashProgress.collectAsState()

    val maxFedoraGiB = remember(pipaStatus) {
        val avail = (pipaStatus.totalSdaBytes - pipaStatus.userdataStartBytes) / (1024L * 1024L * 1024L)
        (avail - 32L).coerceIn(32L, 180L).toFloat()
    }
    var fedoraSlider by remember(maxFedoraGiB) {
        mutableFloatStateOf(minOf(64f, maxFedoraGiB))
    }
    var includeEsp by remember { mutableStateOf(true) }
    val plan = remember(pipaStatus, fedoraSlider, includeEsp) {
        PipaDualBootHelper.buildRepartitionPlan(pipaStatus, fedoraSlider.roundToInt(), includeEsp)
    }

    var username by remember { mutableStateOf("pipa") }
    var password by remember { mutableStateOf("") }
    var rootPassword by remember { mutableStateOf("") }
    var hostname by remember { mutableStateOf("pipa-ubuntu") }
    var autoLogin by remember { mutableStateOf(false) }
    var wifiSsid by remember { mutableStateOf("") }
    var wifiPass by remember { mutableStateOf("") }

    var selectedZipPath by remember(pipaStatus.discoveredZips) {
        mutableStateOf(pipaStatus.discoveredZips.firstOrNull {
            it.contains("ubuntu", ignoreCase = true) || it.contains("fedora", ignoreCase = true)
        } ?: pipaStatus.discoveredZips.firstOrNull())
    }
    var selectedZipUri by remember { mutableStateOf<Uri?>(null) }
    var selectedZipLabel by remember(pipaStatus.discoveredZips) {
        mutableStateOf(selectedZipPath?.substringAfterLast('/') ?: "None selected")
    }
    var clearDtboB by remember { mutableStateOf(true) }
    var applyFirstBoot by remember { mutableStateOf(true) }
    var showFlashConfirm by remember { mutableStateOf(false) }

    val zipPicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) {
            selectedZipUri = uri
            selectedZipPath = null
            selectedZipLabel = uri.lastPathSegment?.substringAfterLast('/') ?: uri.toString()
        }
    }

    val provisionConfig = PipaProvisionConfig(
        username = username,
        password = password,
        rootPassword = rootPassword,
        hostname = hostname,
        autoLogin = autoLogin,
        wifiSsid = wifiSsid,
        wifiPassword = wifiPass
    )

    // 1. Partition Size Calculator (safe TWRP script generator)
    DataCard(title = stringResource(R.string.size_calculator_title)) {
        DataRow("UFS Disk (sda)", PipaDualBootHelper.formatGiB(pipaStatus.totalSdaBytes))
        DataRow("Android Used", PipaDualBootHelper.formatGiB(pipaStatus.dataUsedBytes))
        DataRow(
            "Current Linux",
            if (pipaStatus.hasLinuxPartition) pipaStatus.linuxSizeGiB else "Not created"
        )
        Spacer(Modifier.height(10.dp))
        Text(
            text = "Target Ubuntu Size: ${fedoraSlider.roundToInt()} GiB",
            style = MaterialTheme.typography.titleSmall
        )
        Slider(
            value = fedoraSlider,
            onValueChange = { fedoraSlider = it },
            valueRange = 24f..maxFedoraGiB.coerceAtLeast(32f),
            steps = ((maxFedoraGiB.roundToInt() - 24).coerceAtLeast(1) / 4).coerceAtLeast(0)
        )
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically
        ) {
            Checkbox(checked = includeEsp, onCheckedChange = { includeEsp = it })
            Text("Include 128 MiB UEFI ESP partition (for U-Boot)", style = MaterialTheme.typography.bodySmall)
        }
        Text(
            text = plan.summary,
            style = MaterialTheme.typography.bodyMedium,
            color = if (plan.valid) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.error
        )
        Spacer(Modifier.height(6.dp))
        Text(
            text = "Encrypted F2FS userdata cannot be shrunk while Android is booted. Copy /sdcard/Download/PipaDualBoot/ (boot${pipaStatus.activeSlotSuffix}.img, dtbo${pipaStatus.activeSlotSuffix}.img, and repartition_twrp.sh) to your PC BEFORE running in TWRP, because repartitioning erases /sdcard.",
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant
        )
        Spacer(Modifier.height(8.dp))
        SelectionContainer {
            Text(
                text = plan.script,
                style = MaterialTheme.typography.bodySmall
            )
        }
        Spacer(Modifier.height(10.dp))
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            OutlinedButton(
                modifier = Modifier.weight(1f),
                shape = RoundedCornerShape(4.dp),
                onClick = { clipboard.setText(AnnotatedString(plan.script)) }
            ) {
                Text("Copy Script")
            }
            OutlinedButton(
                modifier = Modifier.weight(1f),
                shape = RoundedCornerShape(4.dp),
                enabled = !isRefreshing && plan.valid,
                onClick = { viewModel.exportRepartitionScript(context, plan.script) }
            ) {
                Text("Save to Download")
            }
        }
    }

    Spacer(Modifier.height(16.dp))

    // 2. Fedora ID / Password / Hostname / Wi-Fi setup
    DataCard(title = stringResource(R.string.account_setup_title)) {
        Text(
            text = "Written to /etc/pipa-firstboot.env on the linux partition and applied automatically before GNOME login on first boot.",
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant
        )
        Spacer(Modifier.height(10.dp))
        OutlinedTextField(
            modifier = Modifier.fillMaxWidth(),
            value = username,
            onValueChange = { username = it },
            label = { Text("Ubuntu Username (ID)") },
            singleLine = true
        )
        Spacer(Modifier.height(8.dp))
        OutlinedTextField(
            modifier = Modifier.fillMaxWidth(),
            value = password,
            onValueChange = { password = it },
            label = { Text("User Password (leave blank to keep default)") },
            visualTransformation = PasswordVisualTransformation(),
            singleLine = true
        )
        Spacer(Modifier.height(8.dp))
        OutlinedTextField(
            modifier = Modifier.fillMaxWidth(),
            value = rootPassword,
            onValueChange = { rootPassword = it },
            label = { Text("Root Password (optional)") },
            visualTransformation = PasswordVisualTransformation(),
            singleLine = true
        )
        Spacer(Modifier.height(8.dp))
        OutlinedTextField(
            modifier = Modifier.fillMaxWidth(),
            value = hostname,
            onValueChange = { hostname = it },
            label = { Text("Hostname") },
            singleLine = true
        )
        Spacer(Modifier.height(8.dp))
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically
        ) {
            Text("Enable GDM Auto-Login", style = MaterialTheme.typography.bodyMedium)
            Switch(checked = autoLogin, onCheckedChange = { autoLogin = it })
        }
        Spacer(Modifier.height(6.dp))
        OutlinedTextField(
            modifier = Modifier.fillMaxWidth(),
            value = wifiSsid,
            onValueChange = { wifiSsid = it },
            label = { Text("Pre-configure Wi-Fi SSID (optional)") },
            singleLine = true
        )
        Spacer(Modifier.height(8.dp))
        OutlinedTextField(
            modifier = Modifier.fillMaxWidth(),
            value = wifiPass,
            onValueChange = { wifiPass = it },
            label = { Text("Wi-Fi Password (optional)") },
            visualTransformation = PasswordVisualTransformation(),
            singleLine = true
        )
        Spacer(Modifier.height(10.dp))
        OutlinedButton(
            modifier = Modifier.fillMaxWidth(),
            shape = RoundedCornerShape(4.dp),
            enabled = !isRefreshing && pipaStatus.hasLinuxPartition,
            onClick = { viewModel.applyFirstBootConfig(context, provisionConfig) }
        ) {
            Text(stringResource(R.string.apply_account_only))
        }
    }

    Spacer(Modifier.height(16.dp))

    // 3. In-App Inactive Slot (Linux) + Linux Partition Flasher
    DataCard(title = "In-App ${pipaStatus.inactiveSlotLabel} (Linux) Flasher") {
        DataRow(
            "Target Boot Slot",
            "${pipaStatus.inactiveSlotLabel} (boot${pipaStatus.inactiveSlotSuffix})"
        )
        HasStatusDataRow(
            label = "Target Linux Partition",
            value = if (pipaStatus.hasLinuxPartition) pipaStatus.linuxSizeGiB else "Missing (repartition first)",
            hasStatus = pipaStatus.hasLinuxPartition
        )
        DataRow("Selected Zip", selectedZipLabel)
        if (pipaStatus.discoveredZips.isNotEmpty()) {
            Spacer(Modifier.height(8.dp))
            Text("Found in /sdcard/Download:", style = MaterialTheme.typography.labelMedium)
            pipaStatus.discoveredZips.forEach { path ->
                val name = path.substringAfterLast('/')
                TextButton(onClick = {
                    selectedZipPath = path
                    selectedZipUri = null
                    selectedZipLabel = name
                }) {
                    Text(if (selectedZipPath == path) "✓ $name" else name)
                }
            }
        }
        Spacer(Modifier.height(6.dp))
        OutlinedButton(
            modifier = Modifier.fillMaxWidth(),
            shape = RoundedCornerShape(4.dp),
            enabled = !isRefreshing,
            onClick = { zipPicker.launch(arrayOf("application/zip", "application/octet-stream", "*/*")) }
        ) {
            Text("Pick pipa-ubuntu-*.zip from Storage")
        }
        Spacer(Modifier.height(6.dp))
        Row(verticalAlignment = Alignment.CenterVertically) {
            Checkbox(checked = clearDtboB, onCheckedChange = { clearDtboB = it })
            Text("Clear dtbo${pipaStatus.inactiveSlotSuffix} (required for mainline kernel/U-Boot)", style = MaterialTheme.typography.bodySmall)
        }
        Row(verticalAlignment = Alignment.CenterVertically) {
            Checkbox(checked = applyFirstBoot, onCheckedChange = { applyFirstBoot = it })
            Text("Apply ID/password & Wi-Fi config right after flash", style = MaterialTheme.typography.bodySmall)
        }
        flashProgress?.let { prog ->
            Spacer(Modifier.height(8.dp))
            Text(prog.stage, style = MaterialTheme.typography.bodySmall)
            if (prog.detail.isNotEmpty()) {
                Text(prog.detail, style = MaterialTheme.typography.labelSmall)
            }
            Spacer(Modifier.height(4.dp))
            if (prog.fraction != null) {
                LinearProgressIndicator(progress = { prog.fraction }, modifier = Modifier.fillMaxWidth())
            } else {
                LinearProgressIndicator(modifier = Modifier.fillMaxWidth())
            }
        }
        Spacer(Modifier.height(10.dp))
        Button(
            modifier = Modifier.fillMaxWidth(),
            shape = RoundedCornerShape(4.dp),
            enabled = !isRefreshing && pipaStatus.hasLinuxPartition && (selectedZipPath != null || selectedZipUri != null),
            onClick = { showFlashConfirm = true }
        ) {
            Text("Flash Ubuntu Zip to ${pipaStatus.inactiveSlotLabel} & Linux")
        }
    }

    if (showFlashConfirm) {
        AlertDialog(
            onDismissRequest = { showFlashConfirm = false },
            title = { Text("Flash Ubuntu to ${pipaStatus.inactiveSlotLabel}?") },
            text = {
                Text("This will write boot.img to boot${pipaStatus.inactiveSlotSuffix}, stream root.img to /dev/block/by-name/linux, and keep ${pipaStatus.activeSlotLabel} Android untouched.")
            },
            confirmButton = {
                Button(onClick = {
                    showFlashConfirm = false
                    viewModel.flashFedora(
                        context = context,
                        zipPath = selectedZipPath,
                        zipUri = selectedZipUri,
                        clearDtboB = clearDtboB,
                        config = provisionConfig,
                        applyFirstBoot = applyFirstBoot
                    )
                }) {
                    Text("Flash Now")
                }
            },
            dismissButton = {
                TextButton(onClick = { showFlashConfirm = false }) {
                    Text("Cancel")
                }
            }
        )
    }
}
