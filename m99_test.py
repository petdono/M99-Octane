"""M99 controls recovered from the installed 2020 vendor executable."""
import argparse, configparser, json, time
from pathlib import Path
from m99_protocol import Mouse, packet

VENDOR=Path(r'C:\Program Files (x86)\MSI RGB GAMING MOUSE M99')
NAMES=['off','solid','colorful-solid','cycle','breathing','colorful-breathing','cycling-breathing','neon','waves','key','colorful-key','cycling-key','tail','colorful-tail','cycling-tail','tail-1','colorful-tail-1','cycling-tail-1','slide','colorful-slide','yo-yo','colorful-yo-yo','cycling-yo-yo','marbles','meteor','colorful-meteor','cycling-meteor']
LEVELS=[10,30,80,160,255]

def effect_args(effect,speed=4,brightness=4):
    if not 0<=effect<=26 or not 0<=speed<=4 or not 0<=brightness<=4:raise ValueError('Effect 0..26; speed/brightness 0..4')
    level=LEVELS[brightness]
    if effect==0:return [0,0,0]
    if effect in [1,2,3]:return [1,level,{1:0,2:1,3:2}[effect]]
    if effect in [4,5,6]:return [2,speed,effect-4]
    if effect==7:return [3,speed,level]
    if effect==8:return [4,speed,level]
    if effect in [9,10,11]:return [5,level,effect-9]
    if effect in [12,13,14]:return [6,4,effect-12]
    if effect in [15,16,17]:return [7,4,effect-15]
    if effect in [18,19]:return [8,level,effect-18]
    if effect in [20,21,22]:return [9,level,((4-speed)<<4)|(effect-20)]
    if effect==23:return [10,level,4-speed]
    if effect in [24,25,26]:return [11,level,{24:0,25:1,26:2}[effect]]

def read_settings(path):
    c=configparser.ConfigParser(strict=False);c.read(path);return c

def numbers(c,key):return [int(x.strip()) for x in c['mouse'][key].split(',')]

def lighting(m,effect,speed,brightness):m.send(0x0d,effect_args(effect,speed,brightness))

def restore_lighting(m,c):
    m.send(0x0c,numbers(c,'fixColor'))
    lighting(m,*numbers(c,'lightValue'))

def read_state(m):
    """Read only known scalar groups; this is not a full memory backup."""
    replies={f'{cmd:02x}':m.send(cmd,read=True).hex() for cmd in [0x80,0x81,0x83,0x8b,0x8c,0x8d]}
    return {'schema':'m99-scalar-backup-v1','device':'04d9:a09f',
            'firmware_bytes':list(bytes.fromhex(replies['80'])[1:3]),
            'rate_raw':bytes.fromhex(replies['81'])[1],
            'dpi_stage':bytes.fromhex(replies['8b'])[1],
            'fixed_rgb':list(bytes.fromhex(replies['8c'])[1:4]),
            'effect_raw':list(bytes.fromhex(replies['8d'])[1:4]),
            'replies':replies,
            'excludes':['key maps','macros','DPI table','palettes','firmware']}

def restore_live_lighting(m,state):
    m.send(0x0c,state['fixed_rgb'])
    m.send(0x0d,state['effect_raw'])
    rgb=list(m.send(0x8c,read=True)[1:4]);effect=list(m.send(0x8d,read=True)[1:4])
    if rgb!=state['fixed_rgb'] or effect!=state['effect_raw']:
        raise RuntimeError('Lighting restoration readback mismatch')

def input_window():
    import tkinter as tk
    root=tk.Tk();root.title('M99 physical input test — close when finished');root.geometry('760x480')
    tk.Label(root,text='Move mouse; click every button; scroll both ways.\nDPI buttons change the mouse internally; use the DPI readback command to check them.\nKeyboard/media/macro assignments may generate keyboard events or act outside this window.',wraplength=720).pack()
    box=tk.Text(root);box.pack(fill='both',expand=True);seen={};start=time.monotonic()
    def record(e):
        key=f'{e.type}: button={getattr(e,"num","")} key={getattr(e,"keysym","")} delta={getattr(e,"delta","")}'
        if str(e.type)=='6':key='motion'
        seen[key]=seen.get(key,0)+1
        if key!='motion':box.insert('end',key+'\n');box.see('end')
    for event in ['<ButtonPress>','<ButtonRelease>','<MouseWheel>','<KeyPress>','<KeyRelease>','<Motion>']:root.bind_all(event,record)
    root.mainloop();return {'seconds':round(time.monotonic()-start,1),'observed_events':seen}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--log',default='m99-session.json');p.add_argument('--settings',type=Path,default=VENDOR/'modules/setting/p1.bin')
    sub=p.add_subparsers(dest='command',required=True)
    sub.add_parser('list');sub.add_parser('status');b=sub.add_parser('backup');b.add_argument('--output',type=Path,default=Path('m99-backup.json'));sub.add_parser('inputs');sub.add_parser('effects')
    t=sub.add_parser('test');t.add_argument('--lighting',action='store_true');t.add_argument('--rates',action='store_true');t.add_argument('--seconds',type=float,default=1)
    d=sub.add_parser('dpi');d.add_argument('stage',type=int,choices=range(1,9))
    r=sub.add_parser('rate');r.add_argument('value',type=int,choices=range(4),help='Vendor raw code 0..3; actual M99 Hz mapping unmeasured')
    c=sub.add_parser('color');c.add_argument('rgb',nargs=3,type=int)
    e=sub.add_parser('effect');e.add_argument('id',type=int,choices=range(27));e.add_argument('--speed',type=int,choices=range(5),default=4);e.add_argument('--brightness',type=int,choices=range(5),default=4)
    sub.add_parser('restore-lighting')
    x=sub.add_parser('experimental');x.add_argument('kind',choices=['dpi-table','keys','macro','gun','keyboard-options','keybank','palette']);x.add_argument('--file',type=Path);x.add_argument('--slot',type=int,default=1);x.add_argument('--count',type=int,default=6);x.add_argument('--execute',action='store_true',help='Without this, only print recovered packets')
    a=p.parse_args()
    if a.command=='effects':
        for i,n in enumerate(NAMES):print(i,n)
        return
    if a.command=='inputs':Path(a.log).write_text(json.dumps(input_window(),indent=2));return
    if a.command=='list':
        import hid
        print(json.dumps(hid.enumerate(0x04d9,0),default=lambda v:v.decode(errors='replace'),indent=2));return
    if a.command=='experimental':
        payload=a.file.read_bytes() if a.file else b''
        if not 0<=a.slot<=255:raise ValueError('Slot must fit one byte')
        if a.kind=='keybank':cmd,args,length=2,[a.slot],0
        elif a.kind=='keys':cmd,args,length=0x12,[a.slot,64,8],64
        elif a.kind=='macro':cmd,args,length=0x13,[a.slot,128],128
        elif a.kind=='gun':cmd,args,length=4,[0,*payload],4
        elif a.kind=='keyboard-options':cmd,args,length=3,list(payload),4
        elif a.kind=='palette':
            length=4 if a.slot==2 else 36;cmd,args=0x10,[a.slot,length]
        else:
            if not 1<=a.count<=8:raise ValueError('DPI count 1..8')
            cmd,args,length=0x11,[a.count,8],8
        if len(payload)!=length:raise ValueError(f'{a.kind} requires exactly {length} bytes; see PROTOCOL.md')
        print(json.dumps({'header':packet(cmd,args).hex(),'payload':payload.hex(),'experimental':True},indent=2))
        if a.kind in ['gun','keyboard-options']:payload=b''
        if not a.execute:return
    m=Mouse()
    try:
        m.authenticate()
        if a.command in ['status','backup']:
            state=read_state(m);print(json.dumps(state,indent=2))
            if a.command=='backup':a.output.write_text(json.dumps(state,indent=2))
        elif a.command=='dpi':m.send(0x0b,[a.stage]);print('Readback stage:',m.send(0x8b,read=True)[1])
        elif a.command=='rate':m.send(1,[a.value]);print('Rate command transferred; Hz/readback unverified.')
        elif a.command=='color':m.send(0x0c,a.rgb);lighting(m,1,4,4)
        elif a.command=='effect':lighting(m,a.id,a.speed,a.brightness)
        elif a.command=='restore-lighting':restore_lighting(m,read_settings(a.settings))
        elif a.command=='experimental':m.send(cmd,args,payload=payload if payload else None)
        elif a.command=='test':
            c=read_settings(a.settings);count=int(c['mouse']['dpiCount']);initial=read_state(m);old=initial['dpi_stage']
            if not 1<=count<=8:raise ValueError('Invalid configured DPI count')
            if not 1<=old<=8:raise RuntimeError('Invalid initial DPI stage; refusing sweep')
            if not 0<=a.seconds<=10:raise ValueError('seconds must be 0..10')
            try:
                for stage in range(1,count+1):
                    m.send(0x0b,[stage]);actual=m.send(0x8b,read=True)[1]
                    if actual!=stage:raise RuntimeError(f'DPI {stage}: returned {actual}')
                    print(f'PASS DPI stage {stage}')
                if a.rates:
                    try:
                        for rate in range(4):m.send(1,[rate]);print('TRANSFERRED vendor raw rate code',rate)
                    finally:
                        m.send(1,[initial['rate_raw']])
                        if m.send(0x81,read=True)[1]!=initial['rate_raw']:raise RuntimeError('Rate restoration readback mismatch')
                if a.lighting:
                    print('Lighting sweep: visual confirmation required; restoration uses live hardware readback.')
                    try:
                        for rgb in [(255,0,0),(0,255,0),(0,0,255)]:m.send(0x0c,rgb);lighting(m,1,4,4);time.sleep(a.seconds)
                        for i,n in enumerate(NAMES):lighting(m,i,4,4);print('TRANSFERRED',i,n);time.sleep(a.seconds)
                    finally:restore_live_lighting(m,initial)
            finally:
                m.send(0x0b,[old]);actual=m.send(0x8b,read=True)[1]
                if actual!=old:raise RuntimeError('DPI restoration failed')
                print('PASS restored DPI stage',old)
            print('Button/macro/recoil behavior: run inputs and follow README. Experimental memory commands are separate.')
    finally:
        Path(a.log).write_text(json.dumps(m.log,indent=2));m.close()
if __name__=='__main__':main()
