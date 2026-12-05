// SPDX-License-Identifier: GPL-2.0-or-later
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <hidsdi.h>
#include <setupapi.h>

#include <array>
#include <cstdint>
#include <mutex>
#include <stdexcept>
#include <vector>
#include <QLabel>
#include "OpenRGBPluginInterface.h"

namespace {
using Packet = std::array<std::uint8_t, 8>;
constexpr std::array<int, 8> pairs{5, 4, 7, 6, 1, 0, 3, 2};
constexpr std::array<std::uint8_t, 8> key{0, '6', '4', 'A', '3', 'E', '2', 0};
constexpr std::array<std::uint8_t, 8> bias{0x25, 0xf6, 0xe4, 0x76, 0x47, 0x54, 0xe6, 0x76};

Packet crypt(Packet bytes, bool decode)
{
    Packet transformed{};
    std::uint64_t word = 0;
    if(decode)
    {
        for(int i=0; i<8; ++i)
            word = (word << 8) | std::uint8_t(bytes[i] - bias[i]);
        word = (word >> 3) | (word << 61);
        for(int i=0; i<8; ++i)
            transformed[pairs[i]] = std::uint8_t(word >> (56 - i*8)) ^ key[i];
    }
    else
    {
        for(int i=0; i<8; ++i)
            word = (word << 8) | (bytes[pairs[i]] ^ key[i]);
        word = (word << 3) | (word >> 61);
        for(int i=0; i<8; ++i)
            transformed[i] = std::uint8_t((word >> (56 - i*8)) + bias[i]);
    }
    return transformed;
}

class WindowsHandle
{
public:
    WindowsHandle() = default;
    explicit WindowsHandle(HANDLE value): value(value) {}
    WindowsHandle(const WindowsHandle&) = delete;
    WindowsHandle& operator=(const WindowsHandle&) = delete;
    ~WindowsHandle() { reset(); }
    void reset(HANDLE next = INVALID_HANDLE_VALUE)
    {
        if(valid()) CloseHandle(value);
        value = next;
    }
    bool valid() const { return value && value != INVALID_HANDLE_VALUE; }
    HANDLE value = INVALID_HANDLE_VALUE;
};

class ControlLock
{
public:
    ControlLock(): mutex(CreateMutexW(nullptr, FALSE, L"Local\\M99-Octane-USB-Control"))
    {
        if(!mutex.valid()) throw std::runtime_error("Cannot create the M99 USB lock");
        DWORD status = WaitForSingleObject(mutex.value, 10000);
        if(status != WAIT_OBJECT_0 && status != WAIT_ABANDONED)
            throw std::runtime_error("M99 USB interface is busy");
    }
    ~ControlLock() { ReleaseMutex(mutex.value); }
private:
    WindowsHandle mutex;
};

class Mouse
{
public:
    void open()
    {
        GUID hid_guid;
        HidD_GetHidGuid(&hid_guid);
        HDEVINFO list = SetupDiGetClassDevsW(&hid_guid, nullptr, nullptr, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE);
        if(list == INVALID_HANDLE_VALUE) throw std::runtime_error("Cannot enumerate HID devices");
        struct Cleanup { HDEVINFO list; ~Cleanup() { SetupDiDestroyDeviceInfoList(list); } } cleanup{list};
        for(DWORD index=0;; ++index)
        {
            SP_DEVICE_INTERFACE_DATA iface{};
            iface.cbSize = sizeof(iface);
            if(!SetupDiEnumDeviceInterfaces(list, nullptr, &hid_guid, index, &iface)) break;
            DWORD size = 0;
            SetupDiGetDeviceInterfaceDetailW(list, &iface, nullptr, 0, &size, nullptr);
            if(size < sizeof(SP_DEVICE_INTERFACE_DETAIL_DATA_W)) continue;
            std::vector<std::uint8_t> detail(size);
            auto* path = reinterpret_cast<SP_DEVICE_INTERFACE_DETAIL_DATA_W*>(detail.data());
            path->cbSize = sizeof(*path);
            if(!SetupDiGetDeviceInterfaceDetailW(list, &iface, path, size, nullptr, nullptr)) continue;
            WindowsHandle probe(CreateFileW(path->DevicePath, 0, FILE_SHARE_READ | FILE_SHARE_WRITE,
                                            nullptr, OPEN_EXISTING, 0, nullptr));
            HIDD_ATTRIBUTES attr{};
            attr.Size = sizeof(attr);
            if(!probe.valid() || !HidD_GetAttributes(probe.value, &attr) ||
               attr.VendorID != 0x04d9 || attr.ProductID != 0xa09f) continue;
            PHIDP_PREPARSED_DATA prep = nullptr;
            if(!HidD_GetPreparsedData(probe.value, &prep)) continue;
            HIDP_CAPS caps{};
            auto status = HidP_GetCaps(prep, &caps);
            HidD_FreePreparsedData(prep);
            if(status != HIDP_STATUS_SUCCESS || caps.UsagePage != 0xff00 || caps.Usage != 0xff00 ||
               caps.FeatureReportByteLength != 9) continue;
            if(handle.valid()) throw std::runtime_error("Connect only one supported M99");
            handle.reset(CreateFileW(path->DevicePath, GENERIC_READ | GENERIC_WRITE,
                                     FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr, OPEN_EXISTING, 0, nullptr));
        }
        if(!handle.valid()) throw std::runtime_error("M99 USB control interface not found");
        auto reply = send({0, 0x39, 0x72, 0xa5, 0xc1, 0, 0, 0}, true);
        if(reply[1]!=0x39 || reply[2]!=0x72 || reply[3]!=0xa5 || reply[4]!=0xc1)
            throw std::runtime_error("M99 handshake failed");
    }

    Packet send(Packet plain, bool read = false)
    {
        ControlLock lock;
        plain[7] = 0xff;
        for(int i=0; i<7; ++i) plain[7] -= plain[i];
        const Packet cipher = crypt(plain, false);
        std::array<std::uint8_t, 9> report{};
        std::copy(cipher.begin(), cipher.end(), report.begin()+1);
        if(!HidD_SetFeature(handle.value, report.data(), ULONG(report.size())))
            throw std::runtime_error("M99 feature write failed");
        if(!read) return {};
        report.fill(0);
        if(!HidD_GetFeature(handle.value, report.data(), ULONG(report.size())))
            throw std::runtime_error("M99 feature read failed");
        Packet raw{};
        std::copy(report.begin()+1, report.end(), raw.begin());
        const auto reply = crypt(raw, true);
        if(reply[0] != plain[0]) throw std::runtime_error("Unexpected M99 feature reply");
        return reply;
    }

    RGBColor read(unsigned int index)
    {
        auto result = send({0x89, std::uint8_t(index)}, true);
        if(result[1]!=index || result[5] || result[6] || result[7])
            throw std::runtime_error("Firmware does not expose this PWM group");
        return ToRGBColor(result[2], result[3], result[4]);
    }

private:
    WindowsHandle handle;
};
} // namespace

class M99DirectPlugin : public QObject, public OpenRGBPluginInterface
{
    Q_OBJECT
    Q_PLUGIN_METADATA(IID OpenRGBPluginInterface_IID FILE "plugin.json")
    Q_INTERFACES(OpenRGBPluginInterface)

public:
    OpenRGBPluginInfo GetPluginInfo() override
    {
        OpenRGBPluginInfo info{};
        info.Name = "M99 Direct PWM";
        info.Description = "Direct USB lighting for the patched MSI M99 mouse";
        info.Version = "1.0";
        info.Label = "M99";
        info.Location = OPENRGB_PLUGIN_LOCATION_SETTINGS;
        info.ProtocolVersion = OPENRGB_PLUGIN_API_VERSION;
        return info;
    }
    unsigned int GetPluginAPIVersion() override { return OPENRGB_PLUGIN_API_VERSION; }
    void Load(OpenRGBPluginAPIInterface* api_ptr) override
    {
        api = api_ptr;
        try
        {
            mouse.open();
            for(unsigned int i=0;i<9;++i) colors.push_back(mouse.read(i));
            try
            {
                RGBColor first=mouse.read(9), second=mouse.read(10);
                colors.push_back(first);
                colors.push_back(second);
            }
            catch(const std::exception&) { /* Nine-group firmware is also supported. */ }
            RGBController_Setup setup{};
            setup.name = "MSI M99 Direct PWM";
            setup.vendor = "MSI";
            setup.description = "M99 Direct PWM USB device";
            setup.location = "USB 04D9:A09F";
            setup.version = "3.01 + Direct PWM";
            setup.type = DEVICE_TYPE_MOUSE;
            setup.object_ptr = this;
            mode direct;
            direct.name = "Direct";
            direct.flags = MODE_FLAG_HAS_PER_LED_COLOR;
            direct.color_mode = MODE_COLORS_PER_LED;
            setup.modes.push_back(direct);
            zone body;
            body.name = "Body";
            body.type = ZONE_TYPE_LINEAR;
            body.leds_min = body.leds_max = body.leds_count = 9;
            setup.zones.push_back(body);
            if(colors.size() == 11)
            {
                for(const auto& label : {"Logo / wheel A", "Logo / wheel B"})
                {
                    zone indicator;
                    indicator.name = label;
                    indicator.type = ZONE_TYPE_SINGLE;
                    indicator.leds_min = indicator.leds_max = indicator.leds_count = 1;
                    setup.zones.push_back(indicator);
                }
            }
            for(unsigned int i=0; i<colors.size(); ++i)
            {
                led item;
                item.name = i < 9 ? "Body " + std::to_string(i+1) : setup.zones[i-8].name;
                item.value = i;
                setup.leds.push_back(item);
            }
            setup.DeviceUpdateLEDs = [](void* self) { static_cast<M99DirectPlugin*>(self)->write_all(); };
            setup.DeviceUpdateSingleLED = [](void* self, int) { static_cast<M99DirectPlugin*>(self)->write_all(); };
            setup.DeviceUpdateZoneLEDs = [](void* self, int) { static_cast<M99DirectPlugin*>(self)->write_all(); };
            setup.DeviceUpdateMode = [](void* self) { static_cast<M99DirectPlugin*>(self)->write_all(); };
            controller = api->CreateVirtualRGBController(&setup);
            if(!controller) throw std::runtime_error("OpenRGB could not create the M99 controller");
            for(unsigned int i=0;i<colors.size();++i) controller->SetColor(i, colors[i]);
            api->RegisterVirtualRGBController(controller);
            status = QString("Connected. %1 PWM groups. Reopen OpenRGB after reconnecting the mouse.").arg(colors.size());
        }
        catch(const std::exception& error)
        {
            status = QString::fromUtf8(error.what());
            api->LogEntry(__FILE__, __LINE__, 2, "M99: %s", error.what());
        }
    }

    QWidget* GetWidget() override { return new QLabel(status); }
    QMenu* GetTrayMenu() override { return nullptr; }
    void Unload() override
    {
        if(controller)
        {
            api->UnregisterVirtualRGBController(controller);
            api->DeleteVirtualRGBController(controller);
            controller = nullptr;
        }
    }
    void OnProfileAboutToLoad() override {}
    void OnProfileLoad(nlohmann::json) override {}
    nlohmann::json OnProfileSave() override { return {}; }
    unsigned char* OnSDKCommand(unsigned int, unsigned char*, unsigned int*) override { return nullptr; }
    void ProfileManagerUpdated(unsigned int) override {}
    void ResourceManagerUpdated(unsigned int) override {}
    void SettingsManagerUpdated(unsigned int) override {}

private:
    void write_all()
    {
        std::lock_guard<std::mutex> guard(write_mutex);
        try
        {
            for(unsigned int i=0;i<colors.size();++i)
            {
                RGBColor color = controller->GetColor(i);
                mouse.send({0x09, std::uint8_t(i), std::uint8_t(color), std::uint8_t(color>>8), std::uint8_t(color>>16)});
            }
        }
        catch(const std::exception& error)
        {
            api->LogEntry(__FILE__, __LINE__, 2, "M99: %s", error.what());
        }
    }
    OpenRGBPluginAPIInterface* api = nullptr;
    RGBControllerInterface* controller = nullptr;
    std::vector<RGBColor> colors;
    Mouse mouse;
    std::mutex write_mutex;
    QString status = "M99 not connected";
};

#include "m99_plugin.moc"
