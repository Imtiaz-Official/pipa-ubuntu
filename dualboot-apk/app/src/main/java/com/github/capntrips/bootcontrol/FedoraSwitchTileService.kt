package com.github.capntrips.bootcontrol

import android.content.ComponentName
import android.content.Intent
import android.content.ServiceConnection
import android.os.Build
import android.os.IBinder
import android.service.quicksettings.Tile
import android.service.quicksettings.TileService
import android.widget.Toast
import com.topjohnwu.superuser.Shell
import com.topjohnwu.superuser.ipc.RootService

class FedoraSwitchTileService : TileService() {

    override fun onStartListening() {
        super.onStartListening()
        qsTile?.apply {
            state = Tile.STATE_INACTIVE
            label = getString(R.string.tile_boot_fedora)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                val active = PipaDualBootHelper.activeSlotSuffix()
                subtitle = if (active == "_a") "Slot B (Linux)" else "Slot A (Linux)"
            }
            updateTile()
        }
    }

    override fun onClick() {
        super.onClick()
        Shell.getShell()
        if (Shell.isAppGrantedRoot() != true) {
            Toast.makeText(this, getString(R.string.root_required), Toast.LENGTH_SHORT).show()
            return
        }
        val pipaStatus = PipaDualBootHelper.probe()
        if (!pipaStatus.hasLinuxPartition) {
            Toast.makeText(this, getString(R.string.linux_partition_missing_msg), Toast.LENGTH_LONG).show()
            return
        }
        val intent = Intent(this, BootControlService::class.java)
        RootService.bind(intent, object : ServiceConnection {
            override fun onServiceConnected(name: ComponentName, service: IBinder) {
                val bootctl = IBootControlService.Stub.asInterface(service)
                val targetSlot = if (bootctl.getCurrentSlot() == 0) 1 else 0
                val bootable = runCatching { bootctl.isSlotBootable(targetSlot)?.value == true }.getOrDefault(false)
                if (!bootable) {
                    Toast.makeText(applicationContext, getString(R.string.target_slot_unbootable), Toast.LENGTH_LONG).show()
                    RootService.unbind(this)
                    return
                }
                val res = bootctl.setActiveBootSlot(targetSlot)
                RootService.unbind(this)
                if (res.success) {
                    PipaDualBootHelper.rebootSystem()
                } else {
                    Toast.makeText(applicationContext, res.errMsg ?: "Slot switch failed", Toast.LENGTH_LONG).show()
                }
            }

            override fun onServiceDisconnected(name: ComponentName) = Unit
        })
    }
}
