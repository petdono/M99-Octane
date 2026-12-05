// SPDX-License-Identifier: GPL-2.0-or-later
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <hidsdi.h>
#include <setupapi.h>

#include <algorithm>
#include <array>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <mutex>
#include <optional>
#include <stdexcept>
#include <thread>
#include <vector>
#include <QCoreApplication>
#include <QEvent>
#include <QPointer>
#include <QSettings>
#include "OpenRGBPluginInterface.h"
#include "octane_page.h"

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
    void close() { handle.reset(); }

    void open()
    {
        close();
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

    void write_dpi_table(const std::array<std::uint8_t, 8>& codes, int count)
    {
        send({0x11, std::uint8_t(count), std::uint8_t(codes.size())});
        std::array<std::uint8_t, 33> report{};
        std::copy(codes.begin(), codes.end(), report.begin() + 1);
        DWORD written = 0;
        if(!WriteFile(handle.value, report.data(), DWORD(report.size()), &written, nullptr) || written != report.size())
            throw std::runtime_error("M99 DPI table transfer failed");
        std::this_thread::sleep_for(std::chrono::milliseconds(120));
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
        info.Name = "M99 Octane";
        info.Description = "MSI M99 hardware settings and direct USB lighting";
        info.Version = "1.1.0";
        info.Label = "M99 Octane";
        info.Location = OPENRGB_PLUGIN_LOCATION_TOP;
        info.ProtocolVersion = OPENRGB_PLUGIN_API_VERSION;
        return info;
    }
    unsigned int GetPluginAPIVersion() override { return OPENRGB_PLUGIN_API_VERSION; }

    void Load(OpenRGBPluginAPIInterface* api_ptr) override
    {
        api = api_ptr;
        const auto path = api->GetConfigurationDirectory() / "M99-Octane.ini";
        settings_path = QString::fromStdWString(path.wstring());
        QSettings settings(settings_path, QSettings::IniFormat);
        bool valid_fps = false;
        const int saved_fps = settings.value("rgb/max_fps", octane::default_fps).toInt(&valid_fps);
        fps = valid_fps ? std::clamp(saved_fps, octane::min_fps, octane::max_fps) : octane::default_fps;
        stopping = false;
        const auto initial = hardware_action(mouse, {octane::Action::Refresh});
        live_state = initial.state;
        replace_controller(initial.detected);
        message = initial.message;
        worker = std::thread([this, streaming = group_count != 0] { run(streaming); });
    }

    QWidget* GetWidget() override
    {
        page = new octane::Page(fps, [this](octane::Request request) { submit(request); },
                                [this](int limit) { set_fps(limit); });
        show_state(true, true);
        return page;
    }

    QMenu* GetTrayMenu() override { return nullptr; }

    void Unload() override
    {
        {
            std::lock_guard<std::mutex> lock(mutex);
            stopping = true;
        }
        wake.notify_one();
        if(worker.joinable()) worker.join();
        mouse.close();
        QCoreApplication::removePostedEvents(this, QEvent::MetaCall);
        replace_controller({});
        pending_request.reset();
        live_state.reset();
        page.clear();
        busy = false;
    }

    void OnProfileAboutToLoad() override {}
    void OnProfileLoad(nlohmann::json) override {}
    nlohmann::json OnProfileSave() override { return {}; }
    unsigned char* OnSDKCommand(unsigned int, unsigned char*, unsigned int*) override { return nullptr; }
    void ProfileManagerUpdated(unsigned int) override {}
    void ResourceManagerUpdated(unsigned int) override {}
    void SettingsManagerUpdated(unsigned int) override {}

private:
    using Clock = std::chrono::steady_clock;
    struct Frame
    {
        std::array<RGBColor, 11> colors{};
        size_t count = 0;
    };
    struct HardwareResult
    {
        std::optional<octane::State> state;
        Frame detected;
        QString message;
    };

    void submit(octane::Request request)
    {
        if(busy) return;
        busy = true;
        message = tr("Communicating with the mouse…");
        show_state(false, false);
        {
            std::lock_guard<std::mutex> lock(mutex);
            pending_request = request;
        }
        wake.notify_one();
    }

    void set_fps(int limit)
    {
        {
            std::lock_guard<std::mutex> lock(mutex);
            fps = limit;
        }
        wake.notify_one();
        QSettings settings(settings_path, QSettings::IniFormat);
        settings.setValue("rgb/max_fps", limit);
        settings.sync();
        if(settings.status() != QSettings::NoError && page)
            page->show_status(tr("FPS limit changed. OpenRGB could not save it to disk."));
    }

    void show_state(bool update_rate, bool update_stage)
    {
        if(!page) return;
        page->set_available(live_state.has_value(), busy);
        page->show_status(message);
        if(live_state)
            page->show_state(*live_state, group_count, update_rate, update_stage);
        else
            page->show_disconnected();
    }

    void enqueue_frame()
    {
        {
            std::lock_guard<std::mutex> lock(mutex);
            if(!controller || stopping) return;
            Frame frame;
            frame.count = group_count;
            for(size_t i = 0; i < frame.count; ++i)
                frame.colors[i] = controller->GetColor(static_cast<unsigned int>(i));
            pending_frame = frame;
        }
        wake.notify_one();
    }

    void run(bool streaming)
    {
        std::optional<Frame> sent;
        auto last_frame = Clock::time_point::min();
        std::unique_lock<std::mutex> lock(mutex);
        while(!stopping)
        {
            if(pending_request)
            {
                const auto request = *pending_request;
                pending_request.reset();
                lock.unlock();
                const auto result = hardware_action(mouse, request);
                if(request.action == octane::Action::Refresh)
                {
                    streaming = result.detected.count != 0;
                    sent.reset();
                }
                QMetaObject::invokeMethod(this, [this, request, result] {
                    if(request.action == octane::Action::Refresh)
                    {
                        if(result.detected.count != group_count)
                            replace_controller(result.detected);
                        live_state = result.state;
                    }
                    else if(result.state)
                    {
                        live_state = result.state;
                    }
                    busy = false;
                    message = result.message;
                    show_state(request.action == octane::Action::Refresh || request.action == octane::Action::SetRate,
                               request.action != octane::Action::SetRate && result.state.has_value());
                }, Qt::QueuedConnection);
                lock.lock();
                continue;
            }

            if(!pending_frame || !streaming)
            {
                wake.wait(lock);
                continue;
            }

            const auto period = std::chrono::microseconds((1000000 + fps - 1) / fps);
            if(last_frame != Clock::time_point::min() && Clock::now() < last_frame + period)
            {
                wake.wait_until(lock, last_frame + period);
                continue;
            }

            const auto frame = *pending_frame;
            pending_frame.reset();
            last_frame = Clock::now();
            lock.unlock();
            try
            {
                ControlLock usb;
                for(size_t i = 0; i < frame.count; ++i)
                {
                    const RGBColor color = frame.colors[i] & 0xffffff;
                    if(sent && sent->count == frame.count && (sent->colors[i] & 0xffffff) == color) continue;
                    mouse.send({0x09, std::uint8_t(i), std::uint8_t(color), std::uint8_t(color >> 8), std::uint8_t(color >> 16)});
                }
                sent = frame;
            }
            catch(const std::exception& error)
            {
                streaming = false;
                const QString reason = QString::fromUtf8(error.what());
                QMetaObject::invokeMethod(this, [this, reason] {
                    message = tr("%1. Use Refresh to resume RGB updates.").arg(reason);
                    show_state(false, false);
                }, Qt::QueuedConnection);
            }
            lock.lock();
        }
    }

    static octane::State read_state(Mouse& mouse)
    {
        return {mouse.send({0x8b}, true)[1], mouse.send({0x81}, true)[1]};
    }

    static Frame detect_groups(Mouse& mouse)
    {
        Frame frame;
        try
        {
            for(unsigned int i = 0; i < 9; ++i) frame.colors[i] = mouse.read(i);
            frame.count = 9;
            frame.colors[9] = mouse.read(9);
            frame.colors[10] = mouse.read(10);
            frame.count = 11;
        }
        catch(const std::exception&) { /* Stock firmware has no direct PWM readback; V2 has nine groups. */ }
        return frame;
    }

    HardwareResult hardware_action(Mouse& mouse, const octane::Request& request)
    {
        using octane::Action;
        HardwareResult result;
        try
        {
            ControlLock usb;
            if(request.action == Action::Refresh)
            {
                mouse.open();
                const auto version = mouse.send({0x80}, true);
                if(version[1] != 3 || version[2] != 1)
                    throw std::runtime_error("Unsupported M99 firmware version");
                result.state = read_state(mouse);
                result.detected = detect_groups(mouse);
                result.message = tr("Live stage and polling rate read.");
                return result;
            }
            if(request.action == Action::SetTable) mouse.write_dpi_table(request.dpi, request.count);
            if(request.action == Action::SetRate)
                mouse.send({0x01, request.rate});
            else
                mouse.send({0x0b, std::uint8_t(request.stage)});
            std::this_thread::sleep_for(std::chrono::milliseconds(20));
            result.state = read_state(mouse);
            if(request.action == Action::SetRate)
                result.message = result.state->rate_code == request.rate
                    ? tr("Polling rate applied and verified.") : tr("Polling rate readback mismatch.");
            else if(result.state->stage != request.stage)
                result.message = tr("Mouse rejected this stage. Check the active stage count.");
            else if(request.action == Action::SetTable)
                result.message = tr("DPI table sent. Active stage verified.");
            else
                result.message = tr("Active DPI stage verified.");
        }
        catch(const std::exception& error)
        {
            result.message = QString::fromUtf8(error.what());
        }
        return result;
    }

    void replace_controller(const Frame& initial)
    {
        RGBControllerInterface* old = nullptr;
        {
            std::lock_guard<std::mutex> lock(mutex);
            old = controller;
            controller = nullptr;
            group_count = 0;
            pending_frame.reset();
        }
        if(old)
        {
            api->UnregisterVirtualRGBController(old);
            api->DeleteVirtualRGBController(old);
        }
        if(!initial.count) return;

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
        if(initial.count == 11)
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
        for(size_t i = 0; i < initial.count; ++i)
        {
            led item;
            item.name = i < 9 ? "Body " + std::to_string(i + 1) : setup.zones[i - 8].name;
            item.value = static_cast<unsigned int>(i);
            setup.leds.push_back(item);
        }

        setup.DeviceUpdateLEDs = [](void* self) { static_cast<M99DirectPlugin*>(self)->enqueue_frame(); };
        setup.DeviceUpdateSingleLED = [](void* self, int) { static_cast<M99DirectPlugin*>(self)->enqueue_frame(); };
        setup.DeviceUpdateZoneLEDs = [](void* self, int) { static_cast<M99DirectPlugin*>(self)->enqueue_frame(); };
        setup.DeviceUpdateMode = [](void* self) { static_cast<M99DirectPlugin*>(self)->enqueue_frame(); };
        auto* next = api->CreateVirtualRGBController(&setup);
        if(!next)
        {
            api->LogEntry(__FILE__, __LINE__, 2, "M99: OpenRGB could not create the lighting controller");
            return;
        }
        for(size_t i = 0; i < initial.count; ++i) next->SetColor(static_cast<unsigned int>(i), initial.colors[i]);
        {
            std::lock_guard<std::mutex> lock(mutex);
            controller = next;
            group_count = initial.count;
        }
        api->RegisterVirtualRGBController(next);
    }

    OpenRGBPluginAPIInterface* api = nullptr;
    RGBControllerInterface* controller = nullptr;
    size_t group_count = 0;
    QPointer<octane::Page> page;
    QString settings_path;
    QString message;
    std::optional<octane::State> live_state;
    bool busy = false;

    std::mutex mutex;
    std::condition_variable wake;
    Mouse mouse;
    std::thread worker;
    std::optional<Frame> pending_frame;
    std::optional<octane::Request> pending_request;
    int fps = octane::default_fps;
    bool stopping = false;
};

#include "m99_plugin.moc"
