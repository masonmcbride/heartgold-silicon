"""Guarded transformations of pinned GX geometry and frame composition."""

def bg_char_address(source):
    """Keep main-engine character uploads in the decoder's 512 KiB space."""
    import hashlib
    import re
    if hashlib.sha256(source.encode()).hexdigest() != 'b4cfbc683741275b2c1dd8c9ba5e4e8144d2e3b7c24232ecc34ba9ac3fd905b7':
        raise ValueError('GX background address source drift')
    # The host SDK wraps BG0/1 at 128 KiB and BG2 at eight character
    # blocks. Main BG uses sixteen blocks; the decoder already honors all
    # four CHARBASE bits. Wrapping uploads can overwrite another layer.
    source, count = re.subn(
        r'\s*#ifndef SDK_BUILD_ARM\s*baseBlock = baseBlock & 131071;\s*#endif',
        '', source)
    if count != 2:
        raise ValueError('GX BG0/1 character address adaptation drift')
    start = source.index('void * G2_GetBG2CharPtr (void)')
    end = source.index('void * G2S_GetBG2CharPtr (void)', start)
    body, count = re.subn(
        r'\s*#ifndef SDK_BUILD_ARM\s*blockID = blockID % 8;\s*#endif',
        '', source[start:end])
    if count != 1:
        raise ValueError('GX BG2 character address adaptation drift')
    return source[:start] + body + source[end:]


def frame(source, reference=False):
    edits = [
        ('if(!sub&&n==0&&(display&8)){a=s[3]/255.f;b=1-a;}',
         'if(!sub&&n==0&&(display&8)){unsigned alpha5=(unsigned(s[3])*31+127)/255;a=(alpha5+1)/32.f;b=1-a;}'),
        ("// Metal's blended readback already contains premultiplied RGB.",
         '// The DS 3D layer supplies straight RGB and five-bit alpha.'),
        ('s[k]*((s_reg_G3X_DISP3DCNT&8)?1.f:a)+c[k]*b', 's[k]*a+c[k]*b'),
    ]
    for old, new in edits:
        if source.count(old) != 1:
            raise ValueError('Native compositor adaptation drift: ' + old)
        source = source.replace(old, new, 1)
    # 3D BG0 has a 512-pixel horizontal scroll region: image, then transparent.
    old = 's=g3+(y*256+x)*4;'
    new = '{unsigned sx=(x+(s_reg_G2_BG0OFS&511))&511;static const u8 empty[4]={};s=sx<256?g3+(y*256+sx)*4:empty;}'
    if source.count(old) != 1:
        raise ValueError('3D layer scroll adaptation drift')
    source = source.replace(old,new,1)
    # Preserve the SDK decoder's direct-color and semitransparent OBJ flags
    # in the decoded layer's alpha byte: 255 normal, 254 semitransparent,
    # 1..16 bitmap EVA. Zero still means no pixel.
    old = 'unsigned index=OBJLine[sub][x]&255;'
    new = 'u32 raw=OBJLine[sub][x];bool bitmap=(raw&0xc0000000u)==0xc0000000u;unsigned index=raw&255;'
    if source.count(old) != 1:
        raise ValueError('Native OBJ decode adaptation drift')
    source = source.replace(old,new,1)
    source = source.replace('if(index){u16 c=reinterpret_cast<u16 *>(sub?s_HW_DB_OBJ_PLTT:s_HW_OBJ_PLTT)[index];',
        'if(bitmap||index){u16 c=bitmap?(raw&32767):reinterpret_cast<u16 *>(sub?s_HW_DB_OBJ_PLTT:s_HW_OBJ_PLTT)[index];',1)
    old = 'G2SIM_PlotPixel(obj[sub][priority],r,g,b,x,y,sub);}'
    new = 'G2SIM_PlotPixel(obj[sub][priority],r,g,b,x,y,sub);bool top=(s_reg_GX_POWCNT>>15)?!sub:sub;size_t pos=((383-y-(top?0:192))*256+x)*4;obj[sub][priority][pos+3]=bitmap?((raw>>24)&31):(raw&0x80000000u)?254:255;}'
    if source.count(old) != 1:
        raise ValueError('Native OBJ layer storage adaptation drift')
    source = source.replace(old,new,1)
    old = 'auto sprite=[&](int p){const u8 *s=obj[sub][p]+offset;if((mask&16)&&s[3]){for(int k=0;k<3;++k)c[k]=s[k];current=4;}};'
    new = '''auto sprite=[&](int p){
        const u8 *s=obj[sub][p]+offset;
        if(!(mask&16)||!s[3])return;
        bool semi=s[3]==254,bitmap=s[3]<=16;
        int mode=(mask&32)?(blend>>6)&3:0;
        float a=bitmap?s[3]/16.f:std::min(16,(int)(alpha&31))/16.f;
        float b=bitmap?1-a:std::min(16,(int)((alpha>>8)&31))/16.f;
        float f=std::min(16,(int)(bldy&31))/16.f;
        for(int k=0;k<3;++k){
            if((mask&32)&&(blend&(1<<(8+current)))&&(semi||bitmap||(mode==1&&(blend&16))))c[k]=std::min(255.f,s[k]*a+c[k]*b);
            else if(!semi&&!bitmap&&mode==2&&(blend&16))c[k]=s[k]+(255-s[k])*f;
            else if(!semi&&!bitmap&&mode==3&&(blend&16))c[k]=s[k]*(1-f);
            else c[k]=s[k];
        }
        current=4;
    };'''
    if source.count(old) != 1:
        raise ValueError('CPU OBJ compositor reference drift')
    source = source.replace(old,new,1)
    if reference:
        # The independent CPU compositor is the original pinned algorithm,
        # compiled only into a differential test. It shares decoded SDK layers.
        source = source.replace('#define LAYER(name) u8 name[', '#define LAYER(name) extern u8 name[')
        for old, new in [
            ('u8 s_SIM_DBG_BGenable[4]={1,1,1,1},s_SIM_DBG_BGSenable[4]={1,1,1,1};', 'extern u8 s_SIM_DBG_BGenable[4],s_SIM_DBG_BGSenable[4];'),
            ('u8 s_SIM_DBG_OAMenable=1,s_SIM_DBG_OAMSenable=1;', 'extern u8 s_SIM_DBG_OAMenable,s_SIM_DBG_OAMSenable;'),
            ('u8 s_mosaicTable[16][256];', 'extern u8 s_mosaicTable[16][256];'),
            ('u32 OBJLine[2][256];u8 OBJWindow[2][256];', 'extern u32 OBJLine[2][256];extern u8 OBJWindow[2][256];'),
            ('SIM_u16ToRGB', 'HG_Reference_u16ToRGB'),
            ('G2Native_ComposeFrame', 'HG_G2ComposeReference'),
            ('G2Native_RenderFrame', 'HG_G2RenderReference'),
        ]:
            if old not in source:
                raise ValueError('CPU compositor reference drift: '+old)
            source = source.replace(old,new)
        return source
    # Keep tile/OAM decode and HBlank delivery, then batch both screens on GPU.
    start = source.index('    bool top=')
    end = source.index('\n}\n}', start)
    source = source[:start] + source[end:]
    source = '#include "g2_metal.h"\n#include <cstdlib>\n' + source
    source = source.replace('    if(HG_G3SubmittedFrames())HG_G3Readback(g3,256*4);',
                            '    HG_G2Scanline scanlines[192]={};')
    snapshots = []
    for sub in range(2):
        bg = 'G2S_DB_' if sub else 'G2_'
        display = 'GXS_DB_' if sub else 'GX_'
        controls = ','.join('s_reg_'+bg+f'BG{i}CNT' for i in range(4))
        regs = ','.join('s_reg_'+bg+n for n in ('BLDCNT','BLDALPHA','BLDY'))
        window = ','.join('s_reg_'+bg+n for n in ('WIN0H','WIN0V','WIN1H','WIN1V','WININ','WINOUT'))
        palette = 's_HW_DB_BG_PLTT' if sub else 's_HW_BG_PLTT'
        snapshots.append(f'        scanlines[y].engine[{sub}]={{s_reg_{display}DISPCNT,{{{controls}}},{regs},s_reg_{display}MASTER_BRIGHT,{window},*reinterpret_cast<u16 *>({palette}),s_reg_{bg}BG0OFS&511}};')
    source = source.replace('        row(false,y);row(true,y);',
                            '        row(false,y);row(true,y);\n        scanlines[y].power=s_reg_GX_POWCNT;\n'+'\n'.join(snapshots))
    source = source.replace('    return output;',
        '    const uint8_t *layers[18]={bg0tex,bg1tex,bg2tex,bg3tex,bg0stex,bg1stex,bg2stex,bg3stex,oam0Tex,oam1Tex,oam2Tex,oam3Tex,oam0sTex,oam1sTex,oam2sTex,oam3sTex,objWindowTex,objWindowsTex};\n'
        '    if(!HG_G2Compose(layers,scanlines,output,256*4))std::abort();\n    return output;')
    # Production CPU decoding writes directly into the persistent scanline
    # buffer, and the returned pixels are a shared view, never a copied image.
    declarations='static const uint8_t *layers[18]={bg0tex,bg1tex,bg2tex,bg3tex,bg0stex,bg1stex,bg2stex,bg3stex,oam0Tex,oam1Tex,oam2Tex,oam3Tex,oam0sTex,oam1sTex,oam2sTex,oam3sTex,objWindowTex,objWindowsTex};'
    old='const u8 *G2Native_ComposeFrame()\n{'
    if source.count(old)!=1:
        raise ValueError('Native frame entry adaptation drift')
    source=source.replace(old,'static const u8 *compose_frame(bool present)\n{\n    '+declarations+'\n    HG_G2Scanline *scanlines=HG_G2BeginFrame(layers);if(!scanlines)std::abort();',1)
    source=source.replace('    HG_G2Scanline scanlines[192]={};','',1)
    start=source.index('    const uint8_t *layers[18]=')
    end=source.index('    return output;',start)+len('    return output;')
    source=source[:start]+'    const uint8_t *pixels=HG_G2EndFrame(present);if(!pixels)std::abort();\n    return pixels;'+source[end:]
    source=source.replace('void G2Native_RenderFrame(){HG_RuntimePresent(G2Native_ComposeFrame());}',
        'const u8 *G2Native_ComposeFrame(){return compose_frame(false); }\nvoid G2Native_RenderFrame(){(void)compose_frame(true);}')
    source=source.replace('u8 output[256*384*4],g3[256*192*4];','')
    source='#include "graphics_memory.h"\n'+source
    old='if((s_reg_GX_DISPSTAT&16)&&(OS_GetIrqMask()&OS_IE_H_BLANK))OS_IRQTable[1]();'
    new='if((s_reg_GX_DISPSTAT&16)&&(OS_GetIrqMask()&OS_IE_H_BLANK)){if(!HG_GraphicsFinishReads())std::abort();OS_IRQTable[1]();}'
    if source.count(old)!=1:
        raise ValueError('Native HBlank GPU handoff adaptation drift')
    source=source.replace(old,new,1)
    return source


def math(source):
    old = 'if((dp<0)!=(dc<0)) {'
    new = ('/* A vertex on the plane is already retained by dc>=0. Re-emitting '
           'it as an intersection creates a duplicate. */\n'
           '            if((dp<0)!=(dc<0) && dp!=0 && dc!=0) {')
    if source.count(old) != 1:
        raise ValueError('GX clipping adaptation drift')
    return source.replace(old,new,1)


def state(source):
    source = '#include "lighting_capture.h"\n' + source
    captures = [
        ('    G3Native_FifoReset();', '    HG_LightingReset();\n    G3Native_FifoReset();'),
        ('    if(count<3||count>4)fail("invalid polygon size");', '''    if(count<3||count>4)fail("invalid polygon size");
    uint32_t lightSurface=0;
    if(HG_LightingEnabled()) {
        int32_t positions[4][4]={},uv[4][2]={},colors[4][3]={};
        for(int i=0;i<count;++i) {
            std::memcpy(positions[i],v[i].nums,16);
            std::memcpy(uv[i],v[i].native_texcoord,8);
            std::memcpy(colors[i],v[i].native_color,12);
        }
        lightSurface=HG_LightingCapture(&matrices[0],&lighting,positions,uv,colors,count,
            polygon_attr,texture,palette,s_reg_G3X_DISP3DCNT);
    }'''),
        ('    bool wire=((polygon_attr>>16)&31)==0;', '''    // Tag only after the DS clipping/equality/accounting decisions.
    for(int i=0;i<n;++i)clipped[i].reserved[1]=lightSurface;
    bool wire=((polygon_attr>>16)&31)==0;'''),
        ('    pending_vertices.swap(vertices); pending_draws.swap(draws);',
         '    HG_LightingSwap();\n    pending_vertices.swap(vertices); pending_draws.swap(draws);'),
    ]
    for old,new in captures:
        if source.count(old)!=1:
            raise ValueError('Lighting capture adaptation drift: '+old)
        source=source.replace(old,new,1)
    start = source.index('    /* Homogeneous determinant avoids a floating-point perspective divide. */')
    end = source.index('    if(!(polygon_attr&',start)
    old = source[start:end]
    if old.count('__int128 area=') != 1 or old.count('clipped[2]') != 1:
        raise ValueError('GX polygon orientation adaptation drift')
    expression = old.split('__int128 area=',1)[1].strip().removesuffix(';')
    new = ("    /* Clipping may leave collinear leading vertices. For a convex GX polygon,\n"
           "     * use the first nonzero fan determinant for its surface orientation. */\n"
           "    __int128 area=0;\n"
           "    for(int i=1;i+1<n && !area;++i) {\n"
           "        const auto &a=clipped[0], &b=clipped[i], &c=clipped[i+1];\n"
           "        area=" + expression + ";\n    }\n")
    source=source[:start]+new+source[end:]
    source='#include "graphics_memory.h"\n#include <new>\n'+source
    allocator='''template<class T, HG_GraphicsArenaKind Kind> struct SharedAllocator {
    using value_type=T;
    template<class U> struct rebind { using other=SharedAllocator<U,Kind>; };
    T *allocate(size_t n) {
        if(n>SIZE_MAX/sizeof(T))throw std::bad_alloc();
        void *p=HG_GraphicsAllocateArena(n*sizeof(T),Kind);
        if(!p)throw std::bad_alloc();
        return static_cast<T *>(p);
    }
    void deallocate(T *,size_t) { /* Process-lifetime arenas. No destructor dependency on Metal. */ }
    bool operator==(const SharedAllocator &) const { return true; }
    bool operator!=(const SharedAllocator &) const { return false; }
};
'''
    source=source.replace('namespace {\n','namespace {\n'+allocator,1)
    storage='''void ensure_geometry_storage()
{
    // SDK G3X_Init does not call G3Native_Reset. Reserve both sides before
    // the first polygon or SWAP, including a clear-only frame. Subsequent
    // reserve calls reuse these same four fixed-capacity arenas.
    vertices.reserve(max_vertices*8); draws.reserve(max_polygons);
    pending_vertices.reserve(max_vertices*8); pending_draws.reserve(max_polygons);
}
'''
    for old,new in [
        ('std::vector<G3NativeVertex>', 'std::vector<G3NativeVertex,SharedAllocator<G3NativeVertex,HG_VERTEX_ARENA>>'),
        ('std::vector<HG_G3Draw>', 'std::vector<HG_G3Draw,SharedAllocator<HG_G3Draw,HG_DRAW_ARENA>>'),
        ('G3NativeMatrix &current()', storage+'G3NativeMatrix &current()'),
        ('    vertices.clear(); draws.clear(); vertices.reserve(max_vertices*8); draws.reserve(max_polygons);\n    pending_vertices.reserve(max_vertices*8); pending_draws.reserve(max_polygons);',
         '    vertices.clear(); draws.clear(); ensure_geometry_storage();'),
        ('void G3SIM_SubmitPolygon(G3SIM_FxVtx_t *v,int count)\n{',
         'void G3SIM_SubmitPolygon(G3SIM_FxVtx_t *v,int count)\n{\n    ensure_geometry_storage();'),
        ('void G3Native_Swap(u32 data)\n{',
         'void G3Native_Swap(u32 data)\n{\n    ensure_geometry_storage();'),
        ('else for(int i=1;i<n-1;++i) { vertices.push_back(clipped[0]); vertices.push_back(clipped[i]); vertices.push_back(clipped[i+1]); }',
         '''else for(int i=1;i<n-1;++i) {
        G3NativeVertex triangle[3]={clipped[0],clipped[i],clipped[i+1]};
        // Opposite-vertex edge bits: only the original clipped perimeter,
        // excluding the internal diagonals introduced by this triangle fan.
        int edges=1|(i==n-2?2:0)|(i==1?4:0);
        for(auto &vertex:triangle){vertex.reserved[0]=edges;vertices.push_back(vertex);}
    }'''),
        ('    G3Native_FifoReset();', '    if(!HG_GraphicsFinishReads())fail("GPU frame handoff failed");\n    G3Native_FifoReset();'),
        ('    vertices.clear(); draws.clear(); polygon_count=ram_vertices=0;',
         '    if(!HG_GraphicsWaitArena(vertices.data())||!HG_GraphicsWaitArena(draws.data()))fail("GPU arena handoff failed");\n    vertices.clear(); draws.clear(); polygon_count=ram_vertices=0;'),
        ('    HG_G3Registers regs={};', '    HG_G3Registers *record=HG_G3BeginSharedRegisters();\n    if(!record)fail("GPU register frame unavailable");\n    HG_G3Registers &regs=*record;regs={};'),
        ('HG_G3Submit(pending_vertices.data()', 'HG_G3SubmitShared(pending_vertices.data()'),
    ]:
        if old not in source:
            raise ValueError('GX shared memory adaptation drift: '+old)
        source=source.replace(old,new)
    # Introsort needs no temporary heap buffer. first is the original unique
    # vertex-stream position, so explicit tie-breaking preserves stable order.
    for old,new in [
        ('std::stable_sort(ordered.begin(),ordered.end()', 'std::sort(ordered.begin(),ordered.end()'),
        ('if((swap_flags&1)&&a.translucent)return false;', 'if((swap_flags&1)&&a.translucent)return a.draw.first<b.draw.first;'),
        ('return a.min_y<b.min_y;', 'if(a.min_y!=b.min_y)return a.min_y<b.min_y;\n        return a.draw.first<b.draw.first;'),
    ]:
        if source.count(old)!=1:
            raise ValueError('GX allocation-free polygon ordering drift: '+old)
        source=source.replace(old,new,1)
    return source


def edge_colors(source):
    old = 'MI_CpuCopy16(rgb_8, (void *)REG_EDGE_COLOR_0_L_ADDR, 16);'
    if source.count(old) != 1:
        raise ValueError('SDK edge-color table adaptation drift')
    writes = []
    for i in range(4):
        writes += [f'    reg_G3X_EDGE_COLOR_{i} = (u32)rgb_8[{2*i}] | ((u32)rgb_8[{2*i+1}] << 16);',
                   f'    reg_G3X_EDGE_COLOR_{i}_L = rgb_8[{2*i}];',
                   f'    reg_G3X_EDGE_COLOR_{i}_H = rgb_8[{2*i+1}];']
    replacement = '''/* These are distinct native C objects, not a contiguous DS port range.
     * Publish packed and halfword views without overwriting adjacent globals. */
#if defined(SDK_NATIVE_G3)
''' + '\n'.join(writes) + '\n#else\n    ' + old + '\n#endif'
    return source.replace(old, replacement, 1)
