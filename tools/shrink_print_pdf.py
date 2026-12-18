import re, sys, zlib, math
from pypdf import PdfReader, PdfWriter
from pypdf.generic import NameObject, NumberObject
from PIL import Image
SRC, DST, DPI = sys.argv[1], sys.argv[2], int(sys.argv[3])
r=PdfReader(SRC); w=PdfWriter()
for p in r.pages:
    for k in ("/PieceInfo","/Thumb","/LastModified"):
        if k in p: del p[NameObject(k)]
    w.add_page(p)
p=w.pages[0]
c=p.get_contents().get_data()
xo=p["/Resources"]["/XObject"]
need={}  # idnum -> (max inch w, max inch h)
for a,b,cc,d,e,f,name in re.findall(rb'([\d.\-]+) ([\d.\-]+) ([\d.\-]+) ([\d.\-]+) ([\d.\-]+) ([\d.\-]+) cm\s*/(\w+) Do',c):
    ref=xo.raw_get("/"+name.decode()); idn=ref.idnum
    iw=math.hypot(float(a),float(b))/72; ih=math.hypot(float(cc),float(d))/72
    o=need.get(idn,(0,0)); need[idn]=(max(o[0],iw),max(o[1],ih))
MODES={1:"L",3:"RGB",4:"CMYK"}
def decode(obj, mode=None, ch=None):
    W,H=int(obj["/Width"]),int(obj["/Height"]); raw=obj.get_data()
    if mode is None:  # kanal sayısını veriden bul (Gray / RGB / CMYK, 8 bit)
        cs=obj.get("/ColorSpace")
        cs=cs.get_object() if hasattr(cs,"get_object") else cs
        if isinstance(cs,list) and cs and str(cs[0])=="/Indexed": return None  # palet indeksi: yeniden örneklenemez
        ch,rem=divmod(len(raw),W*H)
        if rem or ch not in MODES or int(obj.get("/BitsPerComponent",8))!=8: return None
        mode=MODES[ch]
    assert len(raw)==W*H*ch, (len(raw),W,H,ch)
    return Image.frombytes(mode,(W,H),raw)

def resize_premultiplied(img, alpha, size):
    """Renk kanallarını alfa ile çarpıp küçültür, sonra böler: saydam alanın rengi kenara sızmaz."""
    import numpy as np
    a=np.asarray(alpha,dtype=np.float32)/255.0
    c=np.asarray(img,dtype=np.float32)
    if c.ndim==2: c=c[...,None]
    pre=c*a[...,None]
    chans=[Image.fromarray(pre[...,i]).resize(size,Image.LANCZOS) for i in range(pre.shape[2])]
    a2=np.asarray(alpha.resize(size,Image.LANCZOS),dtype=np.float32)/255.0
    out=np.stack([np.asarray(ch_) for ch_ in chans],axis=-1)
    out=np.where(a2[...,None]>1e-4, out/np.maximum(a2[...,None],1e-4), 0)
    out=np.clip(np.rint(out),0,255).astype(np.uint8)
    res=Image.fromarray(out if out.shape[2]>1 else out[...,0], img.mode)
    return res, Image.fromarray(np.clip(np.rint(a2*255),0,255).astype(np.uint8),"L")
def store(obj, img):
    obj._data=zlib.compress(img.tobytes(),9)
    obj[NameObject("/Width")]=NumberObject(img.width); obj[NameObject("/Height")]=NumberObject(img.height)
    obj[NameObject("/Filter")]=NameObject("/FlateDecode")
    if "/DecodeParms" in obj: del obj["/DecodeParms"]
done=set()
for k in xo:
    ref=xo.raw_get(k); idn=ref.idnum
    if idn in done or idn not in need: continue
    done.add(idn); o=ref.get_object()
    W,H=int(o["/Width"]),int(o["/Height"]); iw,ih=need[idn]
    tw,th=math.ceil(iw*DPI),math.ceil(ih*DPI)
    before=round(W/iw)
    if W<=tw*1.05: print(f"{k}: {W}x{H} zaten ~{before} dpi, dokunulmadı"); continue
    img=decode(o)
    if img is None: print(f"{k}: {W}x{H} desteklenmeyen görsel biçimi, dokunulmadı"); continue
    if "/SMask" in o:
        s=o["/SMask"].get_object(); alpha=decode(s,"L",1)
        if img.mode=="RGB":
            # RGBA birlikte küçültülür (PIL alfa ile ön çarpar), şeffaf alanın rengi kenara sızmaz
            rgba=img.copy(); rgba.putalpha(alpha)
            rgba=rgba.resize((tw,th),Image.LANCZOS); store(o,rgba.convert("RGB")); store(s,rgba.getchannel("A"))
        else:
            im2,a2=resize_premultiplied(img,alpha,(tw,th)); store(o,im2); store(s,a2)
    else:
        store(o,img.resize((tw,th),Image.LANCZOS))
    print(f"{k}: {W}x{H} {img.mode} (~{before} dpi) -> {tw}x{th} ({DPI} dpi), basım {iw:.2f}x{ih:.2f} in")
w.compress_identical_objects(remove_duplicates=True, remove_unreferenced=True)
w.write(DST)
