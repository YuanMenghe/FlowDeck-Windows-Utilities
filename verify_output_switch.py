"""Synthetic pipe -> production WAV writer -> MP4 -> decoded stereo samples. No devices."""
import subprocess, sys, tempfile, threading, time, wave
from pathlib import Path
from unittest.mock import patch
from array import array

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/"src"))
import app_audio as a
import video_record as v

FEED="""
import sys,time,struct
assert sys.stdin.buffer.read(1)==bytes([1])
for channel in (0,1):
    if channel:time.sleep(.45)
    for n in range(24):
        # Alternating synthetic PCM pulses sent only over the pipe.
        data=b''.join(struct.pack('<hh',*((0,x) if channel else (x,0))) for x in ([5000]*21+[-5000]*21)*10+[5000]*21)
        sys.stdout.buffer.write(data)
        sys.stdout.buffer.flush()
        time.sleep(.01)
sys.stdin.buffer.read(1)
print('output-changed',file=sys.stderr)
"""

def validate(raw,kind):
    pcm=array("h",raw)
    blocks=[]
    width=a.RATE//50*2
    for i in range(0,len(pcm)-width+1,width):
        blocks.append(tuple(sum(map(abs,pcm[i+c:i+width:2]))/(width//2) for c in (0,1)))
    left=[i for i,(l,r) in enumerate(blocks) if l>1500 and r<300]
    right=[i for i,(l,r) in enumerate(blocks) if r>1500 and l<300]
    assert len(left)>=8 and len(right)>=8,(kind,left,right)
    pause=blocks[max(left)+2:min(right)-1]
    assert len(pause)>=12 and all(max(pair)<100 for pair in pause),(kind,pause)
    print(kind,"PASS left / quiet / right (20 ms blocks)",len(left),len(pause),len(right))

def verify():
    from PIL import Image
    real_open=a.AppTrack._open
    workers=[]
    def inject(self,stack,path,command,stderr):
        assert command==[a.HELPER,"--follow-output"]
        real_open(self,stack,path,[sys.executable,"-I","-B","-c",FEED],stderr)
        workers.append(self)
    def synthetic(stack,folder,system,mic,**kw):
        if mic:raise OSError("no mic fixture")
        assert system
        return [a.DefaultOutput(stack,folder/"fixture.wav")]
    with tempfile.TemporaryDirectory() as tmp,patch.object(a.DefaultOutput,"_open",inject):
        folder=Path(tmp)
        a.quick(folder,threading.Event(),devices=synthetic,scan=lambda:[],maximum=1.6)
        with wave.open(str(folder/"fixture.wav")) as wav:
            assert wav.getframerate()==a.RATE==44100 and wav.getnchannels()==2
            validate(wav.readframes(wav.getnframes()),"WAV")
        stop=threading.Event()
        def image(box):
            if time.monotonic()-workers[-1].start>=1.6:stop.set()
            return Image.new("RGB",(320,180),"white")
        target=folder/"result.mp4"
        saved, reason=v.record((0,0,320,180),target,True,False,stop,threading.Event(),image,synthetic)
        assert saved==target and "切换" in reason,(saved,reason)
        raw=subprocess.check_output([v.encoder(),"-v","error","-i",saved,"-map","0:a:0",
            "-ar",str(a.RATE),"-ac","2","-f","s16le","pipe:1"],timeout=15,creationflags=v.HIDDEN)
        validate(raw,"MP4")
        assert len(workers)==2 and all(t.closed and t.changed and not t.worker.is_alive() and
            t.proc.returncode==0 and t.proc.stderr.closed and t.proc.stdout.closed for t in workers)
        print("PASS two synthetic workers released, no real inputs")

if __name__=="__main__":verify()
