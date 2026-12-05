"""Local M99 configuration UI and bounded host-driven RGB experiment."""
import argparse
import colorsys
import json
import math
import queue
import sys
import threading
import time
from pathlib import Path
import tkinter as tk
from tkinter import ttk, colorchooser, filedialog

from m99_protocol import Mouse
from m99_test import NAMES, effect_args, read_state, restore_live_lighting
from direct_pwm_test import read_group, write_frame

BASE = (Path(sys.executable) if getattr(sys, 'frozen', False) else Path(__file__)).resolve().parent


def stream_color(mode, elapsed, period, rgb):
    if mode == 'Rainbow':
        return tuple(round(c * 255) for c in colorsys.hsv_to_rgb((elapsed / period) % 1, 1, 1))
    if mode == 'Breathe':
        level = (1 + math.cos(2 * math.pi * elapsed / period)) / 2
        return tuple(round(c * level) for c in rgb)
    return tuple(rgb)


class Controller:
    def __init__(self, factory=Mouse):
        self.factory = factory
        self.mouse = None

    def connect(self):
        self.close()
        self.mouse = self.factory()
        try:
            self.mouse.authenticate()
            return read_state(self.mouse)
        except Exception:
            self.close()
            raise

    def close(self):
        if self.mouse:
            try:
                folder = BASE / 'analysis' / 'ui-sessions'
                folder.mkdir(parents=True, exist_ok=True)
                name = time.strftime('%Y%m%d-%H%M%S') + f'-{time.time_ns() % 1000000:06d}.json'
                (folder / name).write_text(json.dumps(self.mouse.log, indent=2))
            finally:
                self.mouse.close()
                self.mouse = None

    def state(self):
        if not self.mouse:
            raise RuntimeError('Connect the M99 first.')
        return read_state(self.mouse)

    def apply(self, kind, values):
        self.state()
        if kind == 'solid':
            self.mouse.send(0x0c, values)
            self.mouse.send(0x0d, [1, 255, 0])
            expected = {'fixed_rgb': list(values), 'effect_raw': [1, 255, 0]}
        elif kind == 'effect':
            self.mouse.send(0x0d, values)
            expected = {'effect_raw': list(values)}
        elif kind == 'dpi':
            self.mouse.send(0x0b, [values])
            expected = {'dpi_stage': values}
        elif kind == 'rate':
            self.mouse.send(0x01, [values])
            expected = {'rate_raw': values}
        else:
            raise ValueError(kind)
        state = self.state()
        if any(state[k] != v for k, v in expected.items()):
            raise RuntimeError('Setting readback differs. Refresh to inspect the current state.')
        return state

    def stream(self, stop, settings, report, clock=time.monotonic):
        before = self.state()
        started = clock()
        frames = 0
        last = None
        direct = settings().get('transport') == 'Direct PWM'
        if direct:
            read_group(self.mouse, 0)  # detect the installed firmware before writing
        direct_started = False
        try:
            config = settings()
            device_animation = config.get('transport') == 'Device animation'
            if device_animation:
                if config['mode'] == 'Live sliders':
                    raise ValueError('Live sliders requires Host RGB writes.')
                if config['mode'] == 'Breathe':
                    self.mouse.send(0x0c, config['rgb'])
                    self.mouse.send(0x0d, effect_args(4, config.get('speed', 2), 4))
                else:
                    self.mouse.send(0x0d, effect_args(7, config.get('speed', 2), 4))
            elif not direct:
                # Color writes can trigger firmware feedback flashes.
                self.mouse.send(0x0d, [1, 255, 0])
            while not stop.is_set():
                config = settings()
                elapsed = clock() - started
                if elapsed >= config['duration']:
                    break
                if device_animation:
                    report({'device_animation': True, 'elapsed': elapsed})
                    stop.wait(.1)
                    continue
                rgb = stream_color(config['mode'], elapsed, config['period'], config['rgb'])
                frame = tuple(stream_color(config['mode'], elapsed + slot * config['period']/9,
                                           config['period'], config['rgb'])
                              for slot in range(9)) if direct else rgb
                tick = clock()
                if frame != last:
                    if direct:
                        direct_started = True
                        write_frame(self.mouse, frame, last)
                    else:
                        self.mouse.send(0x0c, rgb)
                    last = frame
                    frames += 1
                    report({'rgb': rgb, 'frames': frames, 'elapsed': elapsed,
                            'fps': frames / max(clock() - started, .001)})
                stop.wait(max(0, 1 / config['fps'] - (clock() - tick)))
        finally:
            # Runs for Stop, timeout, shutdown, and failed writes. Failure is surfaced.
            if direct and direct_started:
                self.mouse.send(0x0d, before['effect_raw'])
                if self.state()['effect_raw'] != before['effect_raw']:
                    raise RuntimeError('Effect restoration readback mismatch')
            elif not direct:
                restore_live_lighting(self.mouse, before)
        return self.state()


class DemoMouse:
    """Preview the UI without opening HID devices."""
    def __init__(self):
        self.log = []
        self.pwm = [(0, 0, 0)] * 9
        self.values = {0x80: [3, 1], 0x81: [3], 0x83: [0, 15, 240, 72],
                       0x8b: [3], 0x8c: [255, 0, 0], 0x8d: [1, 255, 0]}
    def authenticate(self): pass
    def close(self): pass
    def send(self, cmd, args=(), read=False, payload=None, *, settle=.02):
        self.log.append({'command': cmd, 'args': list(args), 'read': read})
        if cmd == 0x09:
            self.pwm[args[0]] = tuple(args[1:])
            return None
        if cmd == 0x89:
            return bytes([cmd, args[0], *self.pwm[args[0]]]).ljust(8, b'\0')
        if read:
            return bytes([cmd] + self.values[cmd]).ljust(8, b'\0')
        self.values[cmd | 0x80] = list(args)


class App:
    def __init__(self, root, demo=False):
        self.root = root
        root.title('M99 Studio' + (' — DEMO' if demo else ''))
        root.geometry('1050x890')
        root.minsize(1030, 850)
        root.configure(bg='#11151e')
        self.jobs = queue.Queue()
        self.events = queue.Queue()
        self.stop = threading.Event()
        self.closing = False
        self.busy = False
        self.connected = False
        self.state = None
        self.config = {}
        self.controls = []
        self.controller = Controller(DemoMouse if demo else Mouse)
        style = ttk.Style(root)
        style.theme_use('clam')
        style.configure('.', background='#11151e', foreground='#e7eaf2', font=('Segoe UI', 10))
        style.configure('TFrame', background='#11151e')
        style.configure('Card.TLabelframe', background='#11151e', bordercolor='#343e53')
        style.configure('Card.TLabelframe.Label', foreground='#8da8ff', font=('Segoe UI', 11, 'bold'))
        style.configure('TButton', background='#293653', foreground='#ffffff', padding=(12, 7))
        style.map('TButton', background=[('active', '#3a4b72'), ('disabled', '#202633')], foreground=[('disabled', '#7f889b')])
        style.configure('TCombobox', fieldbackground='#242c3d', background='#293653', foreground='#ffffff', arrowcolor='#ffffff')
        style.map('TCombobox', fieldbackground=[('readonly', '#242c3d')], selectbackground=[('readonly', '#242c3d')], selectforeground=[('readonly', '#ffffff')])
        style.configure('TScale', background='#11151e', troughcolor='#293653')
        outer = ttk.Frame(root, padding=24)
        outer.pack(fill='both', expand=True)
        header = ttk.Frame(outer)
        header.pack(fill='x')
        ttk.Label(header, text='M99 STUDIO', font=('Segoe UI', 23, 'bold')).pack(side='left')
        self.device_label = ttk.Label(header, text='Disconnected', foreground='#9ba8c2')
        self.device_label.pack(side='left', padx=20)
        self.connect_button = ttk.Button(header, text='Connect', command=lambda: self.submit('connect'))
        self.connect_button.pack(side='right')
        ttk.Label(outer, text='Lighting, device controls, and a live RGB experiment', foreground='#97a4bf').pack(anchor='w', pady=(3, 16))
        card = self.card(outer, 'COLOR & EFFECT')
        color = ttk.Frame(card)
        color.pack(fill='x')
        self.swatch = tk.Canvas(color, width=125, height=115, bg='#ff0000', highlightthickness=0)
        self.swatch.pack(side='left', padx=(0, 18))
        sliders = ttk.Frame(color)
        sliders.pack(side='left', fill='x', expand=True)
        self.rgb = [tk.DoubleVar(value=v) for v in (255, 0, 0)]
        self.rgb_text = []
        for label, var in zip(('R', 'G', 'B'), self.rgb):
            row = ttk.Frame(sliders)
            row.pack(fill='x', pady=2)
            ttk.Label(row, text=label, width=3).pack(side='left')
            ttk.Scale(row, from_=0, to=255, variable=var, command=self.update_config).pack(side='left', fill='x', expand=True)
            text = ttk.Label(row, width=4)
            text.pack(side='left', padx=(8, 0))
            self.rgb_text.append(text)
        actions = ttk.Frame(color)
        actions.pack(side='left', padx=(16, 0))
        ttk.Button(actions, text='Choose color…', command=self.pick_color).pack(fill='x', pady=3)
        self.button(actions, 'Apply solid color', lambda: self.submit('apply', ('solid', self.current_rgb()))).pack(fill='x', pady=3)
        row = ttk.Frame(card)
        row.pack(fill='x', pady=(14, 0))
        self.effect = tk.StringVar(value='01  solid')
        effect = ttk.Combobox(row, textvariable=self.effect, values=[f'{i:02d}  {n}' for i, n in enumerate(NAMES)], width=24, state='readonly')
        effect.pack(side='left')
        self.controls.append((effect, 'readonly'))
        ttk.Label(row, text='Speed').pack(side='left', padx=(14, 5))
        self.speed = tk.IntVar(value=4)
        self.spin(row, self.speed, 0, 4).pack(side='left')
        ttk.Label(row, text='Brightness').pack(side='left', padx=(14, 5))
        self.brightness = tk.IntVar(value=4)
        self.spin(row, self.brightness, 0, 4).pack(side='left')
        self.button(row, 'Apply effect', self.apply_effect).pack(side='right')
        self.live_label = ttk.Label(card, text='Readback will appear after connecting.', foreground='#97a4bf')
        self.live_label.pack(anchor='w', pady=(10, 0))
        card = self.card(outer, 'LIVE RGB STREAM TEST')
        ttk.Label(card, text='Direct PWM streams to nine RGB groups on patched firmware.', foreground='#b4c1da').pack(anchor='w')
        ttk.Label(card, text='Stop restores the selected effect. Host RGB writes use the stock settings path.', foreground='#97a4bf', font=('Segoe UI', 9)).pack(anchor='w', pady=(3, 10))
        row = ttk.Frame(card)
        row.pack(fill='x')
        self.transport = tk.StringVar(value='Direct PWM')
        transport = ttk.Combobox(row, textvariable=self.transport, values=['Direct PWM', 'Device animation', 'Host RGB writes'], width=18, state='readonly')
        transport.pack(side='left', padx=(0, 10))
        self.controls.append((transport, 'readonly'))
        transport.bind('<<ComboboxSelected>>', self.update_config)
        self.mode = tk.StringVar(value='Rainbow')
        mode = ttk.Combobox(row, textvariable=self.mode, values=['Rainbow', 'Breathe', 'Live sliders'], width=15, state='readonly')
        mode.pack(side='left')
        self.controls.append((mode, 'readonly'))
        mode.bind('<<ComboboxSelected>>', self.update_config)
        self.fps = tk.IntVar(value=5)
        self.period = tk.IntVar(value=6)
        self.duration = tk.IntVar(value=10)
        for label, var, lo, hi in [('FPS', self.fps, 1, 20), ('Cycle (s)', self.period, 1, 30), ('Duration (s)', self.duration, 1, 60)]:
            ttk.Label(row, text=label).pack(side='left', padx=(13, 5))
            spin = ttk.Spinbox(row, from_=lo, to=hi, textvariable=var, width=4, state='readonly', command=self.update_config)
            spin.pack(side='left')
            var.trace_add('write', self.update_config)
        row = ttk.Frame(card)
        row.pack(fill='x', pady=(12, 0))
        self.button(row, 'Start stream', self.start_stream).pack(side='left')
        self.stop_button = ttk.Button(row, text='Stop & restore', command=self.stop.set, state='disabled')
        self.stop_button.pack(side='left', padx=8)
        self.stream_label = ttk.Label(row, text='Ready · device animation, 10 seconds', foreground='#97a4bf')
        self.stream_label.pack(side='left', padx=6)
        card = self.card(outer, 'DEVICE')
        row = ttk.Frame(card)
        row.pack(fill='x')
        self.dpi = tk.IntVar(value=3)
        ttk.Label(row, text='DPI stage').pack(side='left')
        self.spin(row, self.dpi, 1, 8).pack(side='left', padx=8)
        self.button(row, 'Set stage', lambda: self.submit('apply', ('dpi', self.dpi.get()))).pack(side='left')
        self.rate = tk.IntVar(value=3)
        ttk.Label(row, text='Raw rate code').pack(side='left', padx=(20, 0))
        self.spin(row, self.rate, 0, 3).pack(side='left', padx=8)
        self.button(row, 'Set rate', lambda: self.submit('apply', ('rate', self.rate.get()))).pack(side='left')
        self.button(row, 'Refresh', lambda: self.submit('refresh')).pack(side='right')
        ttk.Label(card, text='DPI stages select the stored table. Rate codes 0–3: actual Hz mapping remains unmeasured.', foreground='#97a4bf', font=('Segoe UI', 9)).pack(anchor='w', pady=(8, 0))
        footer = ttk.Frame(outer)
        footer.pack(fill='x', pady=(2, 8))
        self.button(footer, 'Save scalar backup…', self.backup).pack(side='left')
        self.status = ttk.Label(footer, text='Connect to read the current mouse settings.', foreground='#a8b7d6')
        self.status.pack(side='left', padx=14)
        self.history = tk.Text(outer, height=4, bg='#0d1017', fg='#a8b7d6', font=('Consolas', 9), relief='flat', padx=10, pady=8, state='disabled')
        self.history.pack(fill='both', expand=True)
        self.update_config()
        self.set_enabled(False)
        threading.Thread(target=self.work, daemon=True).start()
        root.protocol('WM_DELETE_WINDOW', self.close)
        root.after(75, self.poll)
        self.submit('connect')

    def card(self, parent, title):
        frame = ttk.LabelFrame(parent, text=title, style='Card.TLabelframe', padding=14)
        frame.pack(fill='x', pady=(0, 14))
        return frame

    def button(self, parent, text, command):
        button = ttk.Button(parent, text=text, command=command)
        self.controls.append((button, 'normal'))
        return button

    def spin(self, parent, variable, lo, hi):
        spin = ttk.Spinbox(parent, from_=lo, to=hi, textvariable=variable, width=3, state='readonly')
        self.controls.append((spin, 'readonly'))
        return spin

    def set_enabled(self, enabled):
        for widget, normal in self.controls:
            widget.configure(state=normal if enabled else 'disabled')

    def current_rgb(self):
        return tuple(round(v.get()) for v in self.rgb)

    def update_config(self, *_):
        rgb = self.current_rgb()
        self.swatch.configure(bg='#%02x%02x%02x' % rgb)
        for label, value in zip(self.rgb_text, rgb):
            label.configure(text=str(value))
        try:
            self.config = {'mode': self.mode.get(), 'fps': max(1, min(20, self.fps.get())),
                           'period': max(1, min(30, self.period.get())),
                           'duration': max(1, min(60, self.duration.get())), 'rgb': rgb,
                           'transport': self.transport.get(), 'speed': self.speed.get()}
        except (AttributeError, tk.TclError):
            pass

    def pick_color(self):
        chosen = colorchooser.askcolor(color='#%02x%02x%02x' % self.current_rgb(), parent=self.root)[0]
        if chosen:
            for var, value in zip(self.rgb, chosen): var.set(round(value))
            self.update_config()

    def apply_effect(self):
        self.submit('apply', ('effect', effect_args(int(self.effect.get()[:2]), self.speed.get(), self.brightness.get())))

    def backup(self):
        path = filedialog.asksaveasfilename(parent=self.root, title='Save scalar backup', defaultextension='.json', initialfile='m99-backup.json', filetypes=[('JSON backup', '*.json')])
        if path: self.submit('backup', path)

    def start_stream(self):
        self.update_config()
        if self.transport.get() == 'Device animation' and self.mode.get() == 'Live sliders':
            self.status.configure(text='For Live sliders, select Direct PWM or Host RGB writes.', foreground='#d9b77e')
            return
        self.submit('stream')

    def submit(self, kind, payload=None):
        if self.busy or self.closing: return
        self.busy = True
        if kind == 'stream':
            self.stop.clear()
            self.stop_button.configure(state='normal')
        self.set_enabled(False)
        self.connect_button.configure(state='disabled')
        self.status.configure(text='Streaming…' if kind == 'stream' else 'Working…', foreground='#a8b7d6')
        self.jobs.put((kind, payload))

    def work(self):
        while True:
            kind, payload = self.jobs.get()
            if kind == 'close':
                try: self.controller.close()
                except Exception as error: self.events.put(('error', str(error)))
                self.events.put(('closed', None))
                return
            try:
                if kind == 'connect': state = self.controller.connect()
                elif kind == 'apply': state = self.controller.apply(*payload)
                elif kind == 'stream': state = self.controller.stream(self.stop, lambda: self.config, lambda data: self.events.put(('frame', data)))
                else:
                    state = self.controller.state()
                    if kind == 'backup': Path(payload).write_text(json.dumps(state, indent=2))
                self.events.put(('done', (kind, state)))
            except Exception as error:
                self.events.put(('error', f'{kind}: {error}'))

    def poll(self):
        try:
            while True:
                event, data = self.events.get_nowait()
                if event == 'closed': self.root.destroy(); return
                if event == 'frame':
                    if data.get('device_animation'):
                        self.stream_label.configure(text=f"Device animation · {data['elapsed']:.1f}s · no per-frame writes")
                        continue
                    self.stream_label.configure(text=f"{data['frames']} frames · {data['fps']:.1f} FPS · {data['elapsed']:.1f}s")
                    self.swatch.configure(bg='#%02x%02x%02x' % data['rgb'])
                    continue
                self.busy = False
                self.stop_button.configure(state='disabled')
                self.connect_button.configure(state='normal')
                if event == 'done':
                    kind, self.state = data
                    self.connected = True
                    self.display_state()
                    text = 'Stopped · previous lighting restored and verified' if kind == 'stream' else f'{kind.capitalize()} completed'
                    if kind == 'stream': self.stream_label.configure(text='Stopped · restored')
                    self.status.configure(text=text, foreground='#9fd6b3')
                else:
                    text = data
                    self.connected = self.controller.mouse is not None
                    self.status.configure(text='Operation failed — see details below', foreground='#f0a59e')
                    self.stream_label.configure(text='Stopped · check error / restoration')
                self.history.configure(state='normal')
                self.history.insert('end', text + '\n')
                self.history.see('end')
                self.history.configure(state='disabled')
                self.set_enabled(self.connected and not self.closing)
        except queue.Empty:
            pass
        self.root.after(75, self.poll)

    def display_state(self):
        state = self.state
        fw = '.'.join(map(str, state['firmware_bytes']))
        self.device_label.configure(text=f'04D9:A09F  ·  firmware {fw}', foreground='#9fd6b3')
        self.connect_button.configure(text='Reconnect')
        self.dpi.set(state['dpi_stage'])
        self.rate.set(state['rate_raw'])
        for var, value in zip(self.rgb, state['fixed_rgb']): var.set(value)
        self.update_config()
        self.live_label.configure(text='Readback: RGB #%02X%02X%02X · effect %02X / %02X / %02X' % tuple(state['fixed_rgb'] + state['effect_raw']))

    def close(self):
        if self.closing: return
        self.closing = True
        self.stop.set()
        self.set_enabled(False)
        self.connect_button.configure(state='disabled')
        self.stop_button.configure(state='disabled')
        self.status.configure(text='Restoring lighting and closing…')
        self.jobs.put(('close', None))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--demo', action='store_true', help='Preview without hardware access')
    args = parser.parse_args()
    root = tk.Tk()
    App(root, args.demo)
    root.mainloop()


if __name__ == '__main__':
    main()
