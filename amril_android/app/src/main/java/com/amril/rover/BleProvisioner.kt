package com.amril.rover

import android.annotation.SuppressLint
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothGatt
import android.bluetooth.BluetoothGattCallback
import android.bluetooth.BluetoothGattCharacteristic
import android.bluetooth.BluetoothGattDescriptor
import android.bluetooth.BluetoothManager
import android.bluetooth.BluetoothProfile
import android.bluetooth.BluetoothStatusCodes
import android.bluetooth.le.BluetoothLeScanner
import android.bluetooth.le.ScanCallback
import android.bluetooth.le.ScanResult
import android.bluetooth.le.ScanSettings
import android.content.Context
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.ParcelUuid
import org.json.JSONObject
import java.util.ArrayDeque
import java.util.UUID

/**
 * BLE GATT client for AMRIL Raspberry Pi Wi-Fi Provisioning ("AMRIL-Setup").
 *
 * Shared GATT Contract:
 *  - Local Name: AMRIL-Setup
 *  - Service UUID: 6e400001-b5a3-f393-e0a9-e50e24dcca9e
 *  - RX (Write):   6e400002-b5a3-f393-e0a9-e50e24dcca9e
 *  - TX (Notify):  6e400003-b5a3-f393-e0a9-e50e24dcca9e
 *  - Wire framing: UTF-8 JSON terminated by '\n'
 */
class BleProvisioner(
    private val context: Context,
    private val onEvent: (JSONObject) -> Unit
) {

    companion object {
        const val TARGET_DEVICE_NAME = "AMRIL-Setup"
        val SERVICE_UUID: UUID = UUID.fromString("6e400001-b5a3-f393-e0a9-e50e24dcca9e")
        val RX_CHAR_UUID: UUID = UUID.fromString("6e400002-b5a3-f393-e0a9-e50e24dcca9e")
        val TX_CHAR_UUID: UUID = UUID.fromString("6e400003-b5a3-f393-e0a9-e50e24dcca9e")
        val CCCD_UUID: UUID = UUID.fromString("00002902-0000-1000-8000-00805f9b34fb")

        private const val SCAN_TIMEOUT_MS = 15_000L
        private const val MTU_REQUEST_SIZE = 512
        private const val MTU_FALLBACK_TIMEOUT_MS = 2_000L
        private const val DEFAULT_CHUNK_SIZE = 20
    }

    private val mainHandler = Handler(Looper.getMainLooper())
    private val bluetoothManager =
        context.getSystemService(Context.BLUETOOTH_SERVICE) as? BluetoothManager
    private val bluetoothAdapter: BluetoothAdapter?
        get() = bluetoothManager?.adapter

    private var leScanner: BluetoothLeScanner? = null
    private var isScanning = false
    private val seenAddresses = mutableSetOf<String>()

    private var bluetoothGatt: BluetoothGatt? = null
    private var rxCharacteristic: BluetoothGattCharacteristic? = null
    private var txCharacteristic: BluetoothGattCharacteristic? = null
    private var connectedAddress: String = ""
    private var connectedName: String = TARGET_DEVICE_NAME

    @Volatile
    private var maxChunkSize: Int = DEFAULT_CHUNK_SIZE

    @Volatile
    private var servicesDiscoveredStarted: Boolean = false

    private val writeLock = Any()
    private val writeQueue = ArrayDeque<ByteArray>()
    private var isWriting = false

    private val rxLock = Any()
    private val rxBuffer = StringBuilder()

    private val scanTimeoutRunnable = Runnable {
        stopScan()
    }

    private val mtuFallbackRunnable = Runnable {
        if (!servicesDiscoveredStarted) {
            servicesDiscoveredStarted = true
            discoverServicesSafe()
        }
    }

    private val scanCallback = object : ScanCallback() {
        @SuppressLint("MissingPermission")
        override fun onScanResult(callbackType: Int, result: ScanResult?) {
            val res = result ?: return
            val device = res.device ?: return
            val address = device.address ?: return

            val recordName = res.scanRecord?.deviceName
            val deviceName = try {
                recordName ?: device.name
            } catch (_: SecurityException) {
                recordName
            }
            val serviceUuids = res.scanRecord?.serviceUuids ?: emptyList()

            val matchesUuid = serviceUuids.any { it == ParcelUuid(SERVICE_UUID) }
            val matchesName = deviceName?.equals(TARGET_DEVICE_NAME, ignoreCase = true) == true

            if (!matchesUuid && !matchesName) return

            if (seenAddresses.add(address)) {
                emit(
                    JSONObject().apply {
                        put("type", "device_found")
                        put("name", deviceName ?: TARGET_DEVICE_NAME)
                        put("address", address)
                        put("rssi", res.rssi)
                    }
                )
            }
        }

        override fun onScanFailed(errorCode: Int) {
            isScanning = false
            mainHandler.removeCallbacks(scanTimeoutRunnable)
            emitError("BLE scan failed (code $errorCode)")
            emit(JSONObject().put("type", "scan_stopped"))
        }
    }

    private val gattCallback = object : BluetoothGattCallback() {
        @SuppressLint("MissingPermission")
        override fun onConnectionStateChange(gatt: BluetoothGatt, status: Int, newState: Int) {
            if (status != BluetoothGatt.GATT_SUCCESS && newState != BluetoothProfile.STATE_CONNECTED) {
                val addr = gatt.device?.address ?: connectedAddress
                cleanupGatt(close = true)
                emit(
                    JSONObject().apply {
                        put("type", "disconnected")
                        put("address", addr)
                    }
                )
                emitError("BLE connection error (status $status)")
                return
            }

            when (newState) {
                BluetoothProfile.STATE_CONNECTED -> {
                    connectedAddress = gatt.device?.address ?: connectedAddress
                    connectedName = try {
                        gatt.device?.name ?: TARGET_DEVICE_NAME
                    } catch (_: SecurityException) {
                        TARGET_DEVICE_NAME
                    }
                    maxChunkSize = DEFAULT_CHUNK_SIZE
                    servicesDiscoveredStarted = false
                    clearBuffers()

                    val mtuRequested = try {
                        gatt.requestMtu(MTU_REQUEST_SIZE)
                    } catch (_: Exception) {
                        false
                    }
                    if (mtuRequested) {
                        mainHandler.removeCallbacks(mtuFallbackRunnable)
                        mainHandler.postDelayed(mtuFallbackRunnable, MTU_FALLBACK_TIMEOUT_MS)
                    } else {
                        servicesDiscoveredStarted = true
                        discoverServicesSafe()
                    }
                }

                BluetoothProfile.STATE_DISCONNECTED -> {
                    val addr = gatt.device?.address ?: connectedAddress
                    cleanupGatt(close = true)
                    emit(
                        JSONObject().apply {
                            put("type", "disconnected")
                            put("address", addr)
                        }
                    )
                }
            }
        }

        @SuppressLint("MissingPermission")
        override fun onMtuChanged(gatt: BluetoothGatt, mtu: Int, status: Int) {
            mainHandler.removeCallbacks(mtuFallbackRunnable)
            if (status == BluetoothGatt.GATT_SUCCESS && mtu > 23) {
                maxChunkSize = (mtu - 3).coerceAtMost(509)
            } else {
                maxChunkSize = DEFAULT_CHUNK_SIZE
            }
            if (!servicesDiscoveredStarted) {
                servicesDiscoveredStarted = true
                discoverServicesSafe()
            }
        }

        @SuppressLint("MissingPermission")
        override fun onServicesDiscovered(gatt: BluetoothGatt, status: Int) {
            if (status != BluetoothGatt.GATT_SUCCESS) {
                emitError("GATT service discovery failed (status $status)")
                disconnect()
                return
            }
            val service = gatt.getService(SERVICE_UUID)
            if (service == null) {
                emitError("AMRIL provisioning service not found on device")
                disconnect()
                return
            }
            rxCharacteristic = service.getCharacteristic(RX_CHAR_UUID)
            txCharacteristic = service.getCharacteristic(TX_CHAR_UUID)
            if (rxCharacteristic == null || txCharacteristic == null) {
                emitError("AMRIL provisioning characteristics missing")
                disconnect()
                return
            }

            val tx = txCharacteristic!!
            val notifyOk = gatt.setCharacteristicNotification(tx, true)
            val cccd = tx.getDescriptor(CCCD_UUID)
            if (!notifyOk || cccd == null) {
                // Still emit connected so user can retry or read
                emitConnected()
                return
            }

            val wroteDescriptor = writeDescriptorCompat(
                gatt,
                cccd,
                BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE
            )
            if (!wroteDescriptor) {
                emitError("Failed to enable BLE notifications")
                emitConnected()
            }
        }

        override fun onDescriptorWrite(
            gatt: BluetoothGatt,
            descriptor: BluetoothGattDescriptor,
            status: Int
        ) {
            if (descriptor.uuid == CCCD_UUID) {
                if (status != BluetoothGatt.GATT_SUCCESS) {
                    emitError("BLE notification subscribe failed (status $status)")
                }
                emitConnected()
            }
        }

        override fun onCharacteristicWrite(
            gatt: BluetoothGatt,
            characteristic: BluetoothGattCharacteristic,
            status: Int
        ) {
            synchronized(writeLock) {
                isWriting = false
            }
            if (status != BluetoothGatt.GATT_SUCCESS) {
                synchronized(writeLock) {
                    writeQueue.clear()
                }
                emitError("BLE write failed (status $status)")
                return
            }
            drainWriteQueue()
        }

        override fun onCharacteristicChanged(
            gatt: BluetoothGatt,
            characteristic: BluetoothGattCharacteristic,
            value: ByteArray
        ) {
            if (characteristic.uuid == TX_CHAR_UUID) {
                handleIncomingBytes(value)
            }
        }

        @Deprecated("Deprecated in API 33")
        @Suppress("DEPRECATION")
        override fun onCharacteristicChanged(
            gatt: BluetoothGatt,
            characteristic: BluetoothGattCharacteristic
        ) {
            if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU &&
                characteristic.uuid == TX_CHAR_UUID
            ) {
                val value = characteristic.value ?: return
                handleIncomingBytes(value)
            }
        }
    }

    @SuppressLint("MissingPermission")
    fun startScan() {
        val adapter = bluetoothAdapter
        if (adapter == null) {
            emitError("Bluetooth is not supported on this device")
            return
        }
        if (!adapter.isEnabled) {
            emitError("Bluetooth is turned off. Please enable Bluetooth and try again.")
            return
        }
        val scanner = adapter.bluetoothLeScanner
        if (scanner == null) {
            emitError("BLE scanner unavailable")
            return
        }

        stopScanInternal(emitStopped = false)
        seenAddresses.clear()
        leScanner = scanner
        isScanning = true

        val settings = ScanSettings.Builder()
            .setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY)
            .build()

        try {
            scanner.startScan(null, settings, scanCallback)
            emit(JSONObject().put("type", "scan_started"))
            mainHandler.postDelayed(scanTimeoutRunnable, SCAN_TIMEOUT_MS)
        } catch (e: SecurityException) {
            isScanning = false
            emitError("Missing Bluetooth scan permission")
        } catch (e: Exception) {
            isScanning = false
            emitError("Failed to start BLE scan: ${e.message}")
        }
    }

    fun stopScan() {
        stopScanInternal(emitStopped = true)
    }

    @SuppressLint("MissingPermission")
    private fun stopScanInternal(emitStopped: Boolean) {
        mainHandler.removeCallbacks(scanTimeoutRunnable)
        if (isScanning) {
            isScanning = false
            try {
                leScanner?.stopScan(scanCallback)
            } catch (_: Exception) {
                // Ignore stopScan errors when adapter turned off
            }
            if (emitStopped) {
                emit(JSONObject().put("type", "scan_stopped"))
            }
        }
    }

    @SuppressLint("MissingPermission")
    fun connect(address: String) {
        val adapter = bluetoothAdapter
        if (adapter == null || !adapter.isEnabled) {
            emitError("Bluetooth is turned off")
            return
        }
        stopScanInternal(emitStopped = true)
        cleanupGatt(close = true)

        val device: BluetoothDevice = try {
            adapter.getRemoteDevice(address)
        } catch (_: IllegalArgumentException) {
            emitError("Invalid Bluetooth address: $address")
            return
        }

        connectedAddress = address
        emit(
            JSONObject().apply {
                put("type", "connecting")
                put("address", address)
            }
        )

        try {
            bluetoothGatt = device.connectGatt(
                context,
                false,
                gattCallback,
                BluetoothDevice.TRANSPORT_LE
            )
        } catch (e: SecurityException) {
            emitError("Missing Bluetooth connect permission")
        } catch (e: Exception) {
            emitError("BLE connect failed: ${e.message}")
        }
    }

    @SuppressLint("MissingPermission")
    fun disconnect() {
        val addr = connectedAddress
        val hadGatt = bluetoothGatt != null
        cleanupGatt(close = true)
        if (hadGatt) {
            emit(
                JSONObject().apply {
                    put("type", "disconnected")
                    put("address", addr)
                }
            )
        }
    }

    fun sendJson(jsonStr: String) {
        val gatt = bluetoothGatt
        val rx = rxCharacteristic
        if (gatt == null || rx == null) {
            emitError("Not connected to AMRIL-Setup over Bluetooth")
            return
        }

        val framed = if (jsonStr.endsWith("\n")) jsonStr else "$jsonStr\n"
        val payload = framed.toByteArray(Charsets.UTF_8)
        val chunkSize = maxChunkSize.coerceAtLeast(DEFAULT_CHUNK_SIZE)

        synchronized(writeLock) {
            var offset = 0
            while (offset < payload.size) {
                val end = (offset + chunkSize).coerceAtMost(payload.size)
                writeQueue.addLast(payload.copyOfRange(offset, end))
                offset = end
            }
        }
        drainWriteQueue()
    }

    fun release() {
        stopScanInternal(emitStopped = false)
        cleanupGatt(close = true)
    }

    @SuppressLint("MissingPermission")
    private fun discoverServicesSafe() {
        try {
            bluetoothGatt?.discoverServices()
        } catch (e: Exception) {
            emitError("Failed to discover GATT services: ${e.message}")
        }
    }

    @SuppressLint("MissingPermission")
    private fun drainWriteQueue() {
        val gatt = bluetoothGatt ?: return
        val rx = rxCharacteristic ?: return

        val nextChunk: ByteArray = synchronized(writeLock) {
            if (isWriting || writeQueue.isEmpty()) return
            isWriting = true
            writeQueue.removeFirst()
        }

        val props = rx.properties
        val writeType = if ((props and BluetoothGattCharacteristic.PROPERTY_WRITE) != 0) {
            BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT
        } else {
            BluetoothGattCharacteristic.WRITE_TYPE_NO_RESPONSE
        }

        val ok = writeCharacteristicCompat(gatt, rx, nextChunk, writeType)
        if (!ok) {
            synchronized(writeLock) {
                isWriting = false
                writeQueue.clear()
            }
            emitError("Failed to write command over BLE")
        }
    }

    @SuppressLint("MissingPermission")
    @Suppress("DEPRECATION")
    private fun writeCharacteristicCompat(
        gatt: BluetoothGatt,
        characteristic: BluetoothGattCharacteristic,
        data: ByteArray,
        writeType: Int
    ): Boolean {
        return try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                gatt.writeCharacteristic(characteristic, data, writeType) ==
                    BluetoothStatusCodes.SUCCESS
            } else {
                characteristic.writeType = writeType
                characteristic.value = data
                gatt.writeCharacteristic(characteristic)
            }
        } catch (_: Exception) {
            false
        }
    }

    @SuppressLint("MissingPermission")
    @Suppress("DEPRECATION")
    private fun writeDescriptorCompat(
        gatt: BluetoothGatt,
        descriptor: BluetoothGattDescriptor,
        value: ByteArray
    ): Boolean {
        return try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                gatt.writeDescriptor(descriptor, value) == BluetoothStatusCodes.SUCCESS
            } else {
                descriptor.value = value
                gatt.writeDescriptor(descriptor)
            }
        } catch (_: Exception) {
            false
        }
    }

    private fun handleIncomingBytes(bytes: ByteArray) {
        val text = String(bytes, Charsets.UTF_8)
        val completeLines = mutableListOf<String>()

        synchronized(rxLock) {
            rxBuffer.append(text)
            while (true) {
                val nlIdx = rxBuffer.indexOf("\n")
                if (nlIdx < 0) break
                val line = rxBuffer.substring(0, nlIdx).trim()
                rxBuffer.delete(0, nlIdx + 1)
                if (line.isNotEmpty()) {
                    completeLines.add(line)
                }
            }
        }

        for (line in completeLines) {
            try {
                val parsed = JSONObject(line)
                emit(
                    JSONObject().apply {
                        put("type", "message")
                        put("data", parsed)
                    }
                )
            } catch (_: Exception) {
                emitError("Malformed BLE JSON from robot")
            }
        }
    }

    @SuppressLint("MissingPermission")
    private fun cleanupGatt(close: Boolean) {
        mainHandler.removeCallbacks(mtuFallbackRunnable)
        val gatt = bluetoothGatt
        bluetoothGatt = null
        rxCharacteristic = null
        txCharacteristic = null
        servicesDiscoveredStarted = false
        clearBuffers()

        if (gatt != null) {
            try {
                gatt.disconnect()
            } catch (_: Exception) {
                // Ignore
            }
            if (close) {
                try {
                    gatt.close()
                } catch (_: Exception) {
                    // Ignore
                }
            }
        }
    }

    private fun clearBuffers() {
        synchronized(writeLock) {
            writeQueue.clear()
            isWriting = false
        }
        synchronized(rxLock) {
            rxBuffer.setLength(0)
        }
    }

    private fun emitConnected() {
        emit(
            JSONObject().apply {
                put("type", "connected")
                put("name", connectedName)
                put("address", connectedAddress)
            }
        )
    }

    private fun emitError(message: String) {
        emit(
            JSONObject().apply {
                put("type", "error")
                put("message", message)
            }
        )
    }

    private fun emit(event: JSONObject) {
        mainHandler.post {
            onEvent(event)
        }
    }
}
