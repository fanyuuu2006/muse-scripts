# 直接觀察 Windows GATT 回傳狀態，避免把「已連線」誤當成探索成功。
param([Parameter(Mandatory=$true)][string]$Address)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Devices.Bluetooth.BluetoothLEDevice,Windows.Devices.Bluetooth,ContentType=WindowsRuntime]
$null = [Windows.Devices.Bluetooth.BluetoothCacheMode,Windows.Devices.Bluetooth,ContentType=WindowsRuntime]
$null = [Windows.Devices.Bluetooth.GenericAttributeProfile.GattDeviceServicesResult,Windows.Devices.Bluetooth,ContentType=WindowsRuntime]
$null = [Windows.Devices.Bluetooth.GenericAttributeProfile.GattCharacteristicsResult,Windows.Devices.Bluetooth,ContentType=WindowsRuntime]
function Await-Operation($Operation, [Type]$ResultType) {
    $method = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and
        $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
    } | Select-Object -First 1
    $task = $method.MakeGenericMethod($ResultType).Invoke($null, @($Operation))
    if (-not $task.Wait(30000)) { throw 'Windows GATT 操作超過 30 秒；停止診斷，不重試' }
    return $task.Result
}
$device = $null
$services = @()
try {
    $numericAddress = [Convert]::ToUInt64($Address.Replace(':',''),16)
    $device = Await-Operation ([Windows.Devices.Bluetooth.BluetoothLEDevice]::FromBluetoothAddressAsync($numericAddress)) ([Windows.Devices.Bluetooth.BluetoothLEDevice])
    if ($null -eq $device) { throw 'Windows 未回傳裝置物件，可能未授權或無法存取' }
    Write-Output "裝置名稱：$($device.Name)；連線狀態：$($device.ConnectionStatus)；已配對：$($device.DeviceInformation.Pairing.IsPaired)"
    foreach ($mode in @([Windows.Devices.Bluetooth.BluetoothCacheMode]::Uncached, [Windows.Devices.Bluetooth.BluetoothCacheMode]::Cached)) {
        $result = Await-Operation ($device.GetGattServicesAsync($mode)) ([Windows.Devices.Bluetooth.GenericAttributeProfile.GattDeviceServicesResult])
        Write-Output "探索模式：$mode；Service 狀態：$($result.Status)；協定錯誤：$($result.ProtocolError)；數量：$(@($result.Services).Length)"
        foreach ($service in $result.Services) {
            $services += $service
            $chars = Await-Operation ($service.GetCharacteristicsAsync($mode)) ([Windows.Devices.Bluetooth.GenericAttributeProfile.GattCharacteristicsResult])
            Write-Output "Service：$($service.Uuid)；Characteristic 狀態：$($chars.Status)；協定錯誤：$($chars.ProtocolError)；數量：$(@($chars.Characteristics).Length)"
            foreach ($characteristic in $chars.Characteristics) {
                Write-Output "Characteristic：$($characteristic.Uuid)；屬性：$($characteristic.CharacteristicProperties)"
            }
        }
    }
} finally {
    foreach ($service in $services) { $service.Dispose() }
    if ($null -ne $device) { $device.Dispose() }
    Write-Output 'Windows GATT 診斷物件已釋放；未寫入、配對或解除配對裝置。'
}
