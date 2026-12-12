from pathlib import Path
import struct,zlib,json,hashlib
archive=Path('upstream/pokeheartgold/files/a/0/0/7');data=archive.read_bytes();off=16
while off<len(data):
 magic,size=struct.unpack_from('<4sI',data,off)
 if magic==b'BTAF':rows=[struct.unpack_from('<II',data,off+12+8*i) for i in range(struct.unpack_from('<H',data,off+8)[0])]
 if magic==b'GMIF':blob=data[off+8:off+size]
 off+=size

def member(i):
 a,b=rows[i];d=blob[a:b]
 if d[0]!=0x10:return d
 size=int.from_bytes(d[1:4],'little');out=bytearray();p=4
 while len(out)<size:
  flags=d[p];p+=1
  for bit in range(7,-1,-1):
   if len(out)>=size:break
   if flags&(1<<bit):
    a,b=d[p:p+2];p+=2;distance=((a&15)<<8|b)+1
    for _ in range((a>>4)+3):out.append(out[-distance])
   else:out.append(d[p]);p+=1
 assert len(out)==size
 return bytes(out)

def png(path,w,h,pixels,scale=1):
 def chunk(t,d):return struct.pack('>I',len(d))+t+d+struct.pack('>I',zlib.crc32(t+d)&0xffffffff)
 scan=bytearray()
 for y in range(h):
  row=b''.join(pixels[(y*w+x)*3:(y*w+x+1)*3]*scale for x in range(w))
  scan.extend((b'\0'+row)*scale)
 path.write_bytes(b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',w*scale,h*scale,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(scan))+chunk(b'IEND',b''))

screen=member(2);w,h=struct.unpack_from('<HH',screen,24);entries=struct.unpack_from('<'+str(w*h//64)+'H',screen,36)
for bg,name in [(0,'general'),(2,'city'),(3,'forest')]:
 chars=member(bg+3);assert struct.unpack_from('<I',chars,28)[0]==4 # GX_TEXFMT_PLTT256
 tiles=chars[48:];pal=member(bg*3+176);colors=[]
 for c in struct.unpack_from('<256H',pal,40):
  colors.append(bytes(((c&31)*255//31,((c>>5)&31)*255//31,((c>>10)&31)*255//31)))
 rgb=bytearray()
 for y in range(h):
  for x in range(w):
   tx,ty=x//8,y//8;idx=(ty//32*(w//256)+tx//32)*1024+(ty%32)*32+tx%32
   entry=entries[idx];px,py=x%8,y%8
   if entry&0x400:px=7-px
   if entry&0x800:py=7-py
   index=tiles[(entry&1023)*64+py*8+px];rgb.extend(colors[index])
 out=Path('reports/battle-background')
 png(out/(name+'-day-native.png'),w,h,rgb)
 # Visible first 256x192 screen, enlarged using exact repeated source pixels.
 crop=b''.join(rgb[(y*w)*3:(y*w+256)*3] for y in range(192))
 png(out/(name+'-day-4x.png'),256,192,crop,4)
 print(name,w,h,'tiles',bg+3,'palette',bg*3+176)
Path('reports/battle-background/asset.json').write_text(json.dumps({'archive':str(archive),'sha256':hashlib.sha256(data).hexdigest(),'screen_member':2,'dimensions':[w,h],'day_assets':{'general':[3,176],'city':[5,182],'forest':[6,185]}},indent=2)+'\n')
