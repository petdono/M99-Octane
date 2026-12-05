"""M99 Octane hardware settings. Lighting is managed by OpenRGB."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, ttk

from m99_protocol import Mouse

DPI_CODES = dict(zip((250,500,750,1000,1250,1500,1750,2000,2500,3000,3500,4000),
                     (1,2,3,4,5,6,7,8,0x45,0x46,0x47,0x48)))
RATE_CODES = {125: 8, 250: 4, 500: 2, 1000: 1}
DEFAULT_STAGES = (500,750,1000,1500,2000,4000,2000,2000)
BUTTONS = ('Left click', 'Right click', 'Wheel click', 'Forward', 'Back', 'DPI up', 'DPI down')


def validate_profile(profile):
    count, stages, rate = profile['count'], profile['stages'], profile['rate']
    if type(count) is not int or not 1 <= count <= 8 or len(stages) != 8:
        raise ValueError('A profile needs eight entries and one to eight active stages.')
    if any(type(v) is not int or v not in DPI_CODES for v in stages) or rate not in RATE_CODES:
        raise ValueError('Unsupported DPI or polling rate.')
    return count, stages, rate


def hardware_state(mouse):
    version = mouse.send(0x80, read=True)[1:3]
    if version != b'\x03\x01':
        raise OSError(f'Unsupported mouse firmware {version.hex()}')
    return {'stage': mouse.send(0x8b, read=True)[1], 'raw_rate': mouse.send(0x81, read=True)[1]}


def apply_dpi(mouse, count, stages, active):
    codes = bytes([DPI_CODES[value] for value in stages[:count]] + [0x80]*(8-count))
    mouse.send(0x11, [count, 8], payload=codes)
    mouse.send(0x0b, [active])
    if mouse.send(0x8b, read=True)[1] != active:
        raise OSError('The mouse did not confirm the selected stage.')
    # This USB interface cannot read back the full DPI table.
    return hardware_state(mouse)


class Octane:
    BG = '#111417'
    PANEL = '#1a1f24'
    FG = '#e9eff2'
    MUTED = '#a4b2ba'
    ACCENT = '#f5704e'

    def __init__(self, root, demo=False):
        self.root, self.demo = root, demo
        self.exec = ThreadPoolExecutor(max_workers=1)
        self.last = None
        self.commands = []
        self.busy = False
        root.title('M99 Octane')
        root.geometry('1180x650')
        root.minsize(1050, 610)
        root.configure(background=self.BG)
        style = ttk.Style(root)
        style.theme_use('clam')
        style.configure('.', background=self.BG, foreground=self.FG, font=('Segoe UI', 10))
        style.configure('TButton', padding=(10, 6), background='#27333b')
        style.map('TButton', background=[('active','#3b505c')])
        style.configure('TCombobox', fieldbackground='#27333b', selectbackground='#27333b', selectforeground=self.FG)
        style.map('TCombobox', fieldbackground=[('readonly','#27333b')])
        outer = ttk.Frame(root, padding=24)
        outer.pack(fill='both', expand=True)
        header = ttk.Frame(outer)
        header.pack(fill='x', pady=(0,18))
        ttk.Label(header, text='M99 OCTANE', foreground=self.ACCENT, font=('Segoe UI',25,'bold')).pack(side='left')
        self.connection = ttk.Label(header, text='Connecting…', foreground=self.MUTED)
        self.connection.pack(side='left', padx=20)
        self.button(header, 'Refresh', self.refresh).pack(side='right')
        content = ttk.Frame(outer)
        content.pack(fill='both', expand=True)
        content.columnconfigure(1, weight=1)
        content.rowconfigure(0,weight=1)
        left = self.card(content, 'BUTTONS', 0)
        ttk.Label(left, text='Factory assignments', foreground=self.MUTED).pack(anchor='w', pady=(0,9))
        for index, binding in enumerate(BUTTONS,1):
            ttk.Label(left,text=f'{index:02}     {binding}').pack(anchor='w', pady=4)
        ttk.Separator(left).pack(fill='x', pady=15)
        ttk.Label(left, text='POLLING RATE', foreground=self.ACCENT, font=('Segoe UI',11,'bold')).pack(anchor='w')
        self.rate = tk.StringVar(value='1000')
        self.choose(left,self.rate,[str(v) for v in RATE_CODES],10).pack(anchor='w', pady=8)
        self.button(left, 'Apply polling rate', self.set_rate).pack(anchor='w')
        self.raw_rate = ttk.Label(left,text='',foreground=self.MUTED)
        self.raw_rate.pack(anchor='w',pady=8)
        diagram = tk.Canvas(content, bg=self.BG, highlightthickness=0, width=325, height=430)
        diagram.grid(row=0,column=1,sticky='nsew')
        diagram.bind('<Configure>',lambda event:self.draw_mouse(diagram,event.width,event.height))
        right = self.card(content, 'SENSITIVITY', 2)
        self.count = tk.StringVar(value='6')
        self.active = tk.StringVar(value='1')
        row=ttk.Frame(right);row.pack(fill='x',pady=(0,9))
        ttk.Label(row,text='Stage count').pack(side='left')
        self.choose(row,self.count,[str(i) for i in range(1,9)],3).pack(side='left',padx=(8,16))
        ttk.Label(row,text='Active').pack(side='left')
        self.choose(row,self.active,[str(i) for i in range(1,9)],3).pack(side='right')
        self.values=[tk.StringVar(value=str(v)) for v in DEFAULT_STAGES]
        for offset in (0,4):
            row=ttk.Frame(right);row.pack(fill='x',pady=4)
            for i in range(offset,offset+4):
                cell=ttk.Frame(row);cell.pack(side='left',padx=(0,6))
                ttk.Label(cell,text=f'Stage {i+1}',foreground=self.MUTED).pack(anchor='w')
                self.choose(cell,self.values[i],[str(v) for v in DPI_CODES],5).pack(pady=4)
        ttk.Label(right,text='DPI table draft · starts from factory defaults.',foreground=self.MUTED).pack(anchor='w',pady=(9,3))
        row=ttk.Frame(right);row.pack(fill='x',pady=7)
        self.button(row,'Select active stage',self.set_stage).pack(side='left',padx=(0,6))
        self.button(row,'Apply DPI table',self.set_dpi).pack(side='left')
        ttk.Separator(right).pack(fill='x',pady=10)
        ttk.Label(right,text='LOCAL PROFILES',foreground=self.ACCENT,font=('Segoe UI',11,'bold')).pack(anchor='w')
        row=ttk.Frame(right);row.pack(fill='x',pady=7)
        self.button(row,'Load draft',self.load).pack(side='left',padx=(0,6))
        self.button(row,'Save draft',self.save).pack(side='left')
        footer=ttk.Frame(outer);footer.pack(fill='x',pady=(13,0))
        self.status=ttk.Label(footer,text='');self.status.pack(side='left')
        ttk.Label(footer,text='Lighting in OpenRGB',foreground=self.MUTED).pack(side='right')
        root.protocol('WM_DELETE_WINDOW',self.close)
        self.refresh()

    def button(self,parent,label,action):
        item=ttk.Button(parent,text=label,command=action)
        self.commands.append(item)
        return item

    def card(self, parent, title, column):
        full=ttk.Frame(parent,padding=15,relief='solid',borderwidth=1)
        full.grid(row=0,column=column,sticky='nsew')
        ttk.Label(full,text=title,foreground=self.ACCENT,font=('Segoe UI',13,'bold')).pack(anchor='w',pady=(0,12))
        return full

    def choose(self,parent,var,values,width):
        return ttk.Combobox(parent,textvariable=var,values=values,width=width,state='readonly')

    def draw_mouse(self,c,w,h):
        c.delete('all')
        x,y=w/2,h/2
        c.create_line(x,y-142,x,y-175,fill='#52636a',width=3)
        outline=[(-70,-108),(-48,-139),(0,-147),(48,-139),(70,-108),(76,-35),(76,65),(55,119),(0,138),(-55,119),(-76,65),(-76,-35)]
        c.create_polygon([(x+a,y+b) for a,b in outline],smooth=True,fill=self.PANEL,outline='#60737e',width=2)
        c.create_line(x-73,y-36,x+73,y-36,fill='#60737e')
        c.create_line(x,y-145,x,y-37,fill='#60737e')
        c.create_rectangle(x-8,y-119,x+8,y-76,fill='#52636a',outline=self.ACCENT,width=2)
        c.create_rectangle(x-9,y-26,x+9,y-4,fill='#27333b',outline='#60737e')
        c.create_rectangle(x-9,y+4,x+9,y+25,fill='#27333b',outline='#60737e')
        for i,(dx,dy,ex,ey) in enumerate([(-37,-103,-112,-115),(37,-103,112,-115),(0,-96,0,-175),(-68,-16,-112,-23),(-74,19,-112,23),(0,-15,112,-25),(0,16,112,18)],1):
            c.create_line(x+dx,y+dy,x+ex,y+ey,fill='#81929d')
            c.create_oval(x+ex-11,y+ey-11,x+ex+11,y+ey+11,fill=self.BG,outline=self.ACCENT)
            c.create_text(x+ex,y+ey,text=str(i),fill=self.FG,font=('Segoe UI',9,'bold'))
        c.create_text(x,y+80,text='OCTANE',fill=self.MUTED,font=('Segoe UI',12,'bold'))

    def submit(self, operation, done):
        if self.busy:
            return
        self.busy=True
        for button in self.commands:button.state(['disabled'])
        self.status.configure(text='Communicating with mouse…')
        def work():
            if self.demo:
                return operation(None)
            mouse=Mouse()
            try:
                mouse.authenticate()
                return operation(mouse)
            finally:
                mouse.close()
        future=self.exec.submit(work)
        def poll():
            if not future.done():
                self.root.after(40,poll)
                return
            self.busy=False
            for button in self.commands:button.state(['!disabled'])
            try:
                state=future.result()
                self.last=state
                self.connection.configure(text=f"{'Demo' if self.demo else 'Connected'}  ·  active stage {state['stage']}")
                self.status.configure(text=done)
            except Exception as error:
                self.status.configure(text=str(error))
        self.root.after(40,poll)

    def refresh(self):
        self.submit(lambda m:hardware_state(m) if m else {'stage':1,'raw_rate':1},'Live stage and polling read.')
        self.root.after(100,self.sync_live)

    def sync_live(self):
        if self.busy:
            self.root.after(80,self.sync_live)
        elif self.last:
            self.active.set(str(self.last['stage']))
            rate=next((hz for hz,code in RATE_CODES.items() if code==self.last['raw_rate']),None)
            if rate:self.rate.set(str(rate))
            self.raw_rate.configure(text=f'Live: {rate} Hz' if rate else f"Live raw code: {self.last['raw_rate']}")

    def profile(self):
        return {'count':int(self.count.get()),'stages':[int(v.get()) for v in self.values],'rate':int(self.rate.get())}

    def set_rate(self):
        code=RATE_CODES[int(self.rate.get())]
        active=int(self.active.get())
        def operation(mouse):
            if not mouse:return {'stage':active,'raw_rate':code}
            hardware_state(mouse)
            mouse.send(1,[code])
            state=hardware_state(mouse)
            if state['raw_rate']!=code:raise OSError('Polling rate readback mismatch.')
            return state
        self.submit(operation,'Polling rate applied and verified.')
        self.root.after(100,self.sync_live)

    def set_stage(self):
        active=int(self.active.get())
        def operation(mouse):
            if not mouse:return {'stage':active,'raw_rate':1}
            hardware_state(mouse);mouse.send(0x0b,[active]);state=hardware_state(mouse)
            if state['stage']!=active:raise OSError('Mouse rejected this stage. Check the active stage count.')
            return state
        self.submit(operation,'Active DPI stage verified.')

    def set_dpi(self):
        count,stages,_=validate_profile(self.profile())
        active=min(int(self.active.get()),count)
        def operation(mouse):
            if not mouse:return {'stage':active,'raw_rate':1}
            hardware_state(mouse)
            return apply_dpi(mouse,count,stages,active)
        self.submit(operation,'DPI table sent. Active stage verified.')
        self.root.after(100,self.sync_live)

    def save(self):
        path=filedialog.asksaveasfilename(defaultextension='.json',filetypes=[('Octane profile','*.json')])
        if path:
            try:
                profile=self.profile();validate_profile(profile)
                Path(path).write_text(json.dumps(profile,indent=2),encoding='utf-8')
                self.status.configure(text='Draft saved.')
            except (OSError,ValueError) as error:self.status.configure(text=str(error))

    def load(self):
        path=filedialog.askopenfilename(filetypes=[('Octane profile','*.json')])
        if path:
            try:
                count,stages,rate=validate_profile(json.loads(Path(path).read_text(encoding='utf-8')))
                self.count.set(str(count));self.rate.set(str(rate))
                for var,value in zip(self.values,stages):var.set(str(value))
                self.status.configure(text='Draft loaded. Apply the settings you want to write.')
            except (OSError,ValueError,KeyError,TypeError) as error:self.status.configure(text=str(error))

    def close(self):
        if self.busy:
            self.root.after(100,self.close)
        else:
            self.exec.shutdown(wait=False)
            self.root.destroy()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--demo',action='store_true')
    root=tk.Tk();Octane(root,p.parse_args().demo);root.mainloop()


if __name__=='__main__':main()
