"""Stream restoration, cancellation, and transport failure tests without hardware."""
import unittest
from m99_ui import Controller, DemoMouse, stream_color

class Timer:
    def __init__(self): self.now=0.; self.cancelled=False
    def clock(self): return self.now
    def is_set(self): return self.cancelled
    def wait(self, seconds): self.now += max(seconds, .001)

def config(mode='Rainbow'):
    return {'mode':mode,'fps':5,'period':6,'duration':1,'rgb':(12,34,56)}

class StreamTests(unittest.TestCase):
    def controller(self, factory=DemoMouse):
        c=Controller(factory);c.connect()
        c.mouse.values[0x8c]=[12,34,56]
        c.mouse.values[0x8d]=[4,2,160]
        return c
    def assert_restored(self,c):
        self.assertEqual(c.mouse.values[0x8c],[12,34,56])
        self.assertEqual(c.mouse.values[0x8d],[4,2,160])
    def test_timed_stream_restores_exact_previous_effect(self):
        c=self.controller();t=Timer();frames=[]
        c.stream(t,config,frames.append,t.clock)
        self.assert_restored(c)
        self.assertGreaterEqual(len(frames),5)
        self.assertLessEqual(len(frames),6)
        # Mode set once before stream, once on restore; no per-frame mode writes.
        writes=[x for x in c.mouse.log if not x['read']]
        self.assertEqual(sum(x['command']==0x0d for x in writes),2)
    def test_stop_does_not_send_more_frames(self):
        c=self.controller();t=Timer();frames=[]
        def report(frame): frames.append(frame);t.cancelled=True
        c.stream(t,config,report,t.clock)
        self.assertEqual(len(frames),1);self.assert_restored(c)
    def test_write_failure_still_restores(self):
        class FailOnce(DemoMouse):
            def __init__(self): super().__init__();self.failed=False
            def send(self,cmd,args=(),read=False,payload=None):
                if cmd==0x0c and not read and not self.failed:
                    self.failed=True;raise OSError('simulated write failure')
                return super().send(cmd,args,read,payload)
        c=self.controller(FailOnce);t=Timer()
        with self.assertRaisesRegex(OSError,'simulated'):
            c.stream(t,config,lambda _:None,t.clock)
        self.assert_restored(c)
    def test_live_sliders_and_duplicate_suppression(self):
        c=self.controller();t=Timer();frames=[]
        c.stream(t,lambda:config('Live sliders'),frames.append,t.clock)
        self.assertEqual(len(frames),1);self.assert_restored(c)
    def test_device_animation_has_no_per_frame_writes(self):
        for mode in ['Rainbow','Breathe']:
            c=self.controller();t=Timer();frames=[]
            cfg=config(mode);cfg['transport']='Device animation';cfg['speed']=2
            c.stream(t,lambda:cfg,frames.append,t.clock)
            self.assert_restored(c)
            writes=[x for x in c.mouse.log if not x['read']]
            self.assertEqual(len(writes),3 if mode=='Rainbow' else 4)
            self.assertTrue(all(x.get('device_animation') for x in frames))
    def test_device_animation_stop_restores(self):
        c=self.controller();t=Timer();cfg=config();cfg['transport']='Device animation'
        def report(_):t.cancelled=True
        c.stream(t,lambda:cfg,report,t.clock)
        self.assert_restored(c)
    def test_color_patterns(self):
        self.assertEqual(stream_color('Rainbow',0,6,(1,2,3)),(255,0,0))
        self.assertEqual(stream_color('Rainbow',2,6,(1,2,3)),(0,255,0))
        self.assertEqual(stream_color('Breathe',3,6,(12,34,56)),(0,0,0))
        self.assertEqual(stream_color('Live sliders',1,6,(12,34,56)),(12,34,56))

if __name__=='__main__':unittest.main()
