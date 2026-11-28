/* Offscreen test of the exact compute-to-display pass; no game/window needed. */
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include "../hardware_drivers/metal/g2_metal.h"
#include "../hardware_drivers/metal/graphics_memory.h"
#include <cassert>
#include <cstdio>
#include <vector>
#include <cstring>
alignas(16384) static uint8_t storage[18][256*384*4];
alignas(16384) static uint8_t sceneVRAM[0xa4000];
extern "C" { extern volatile uint16_t s_reg_G3X_DISP3DCNT; }
int main(int argc,char **argv) {
    bool native=argc==2 && !std::strcmp(argv[1],"native");
    @autoreleasepool {
        const uint8_t *layers[18];for(unsigned i=0;i<18;++i)layers[i]=storage[i];
        for(unsigned i=0;i<256*384;++i) {
            storage[0][i*4]=255;storage[0][i*4+3]=255;
            storage[4][i*4+2]=255;storage[4][i*4+3]=255;
        }
        id<MTLDevice> device=MTLCreateSystemDefaultDevice();assert(device);
        auto *desc=[MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm width:800 height:900 mipmapped:NO];
        desc.storageMode=MTLStorageModeShared;desc.usage=MTLTextureUsageRenderTarget;
        id<MTLTexture> target=[device newTextureWithDescriptor:desc];assert(target);
        HG_G2Scanline *lines=HG_G2BeginFrame(layers);assert(lines);
        for(unsigned y=0;y<192;++y) {
            lines[y]={};lines[y].power=1<<15;
            for(auto &e:lines[y].engine)e.display=(1<<16)|(1<<8);
        }
        assert(!HG_G2BeginFrame(layers)); // One explicit CPU producer owns a frame.
        const uint8_t *pixels=HG_G2EndFrameToTexture(target);assert(pixels);
        auto before=HG_GraphicsGetMemoryStats();
        for(unsigned i=0;i<32;++i) {
            assert(HG_G2BeginFrame(layers)==lines);
            assert(HG_G2EndFrameToTexture(target)==pixels);
        }
        auto after=HG_GraphicsGetMemoryStats();
        assert(before.buffers==after.buffers && before.textures==after.textures && before.shared_views==after.shared_views);
        assert(!after.output_copy_bytes && !after.scanline_copy_bytes);
        std::vector<uint8_t> image(800*900*4);
        [target getBytes:image.data() bytesPerRow:800*4 fromRegion:MTLRegionMake2D(0,0,800,900) mipmapLevel:0];
        auto at=[&](unsigned x,unsigned y){return image.data()+(y*800+x)*4;};
        assert(at(400,225)[2]==255 && at(400,225)[0]==0); // BGRA top red.
        assert(at(400,675)[0]==255 && at(400,675)[2]==0); // BGRA bottom blue.
        assert(at(0,450)[0]==0 && at(0,450)[1]==0 && at(0,450)[2]==0 && at(0,450)[3]==255);
        assert(!HG_G2EndFrame(0));
        // Actual shared geometry must retain detail within each original DS
        // pixel, while displaying only original point-sampled colors.
        auto *vertices=static_cast<G3NativeVertex *>(HG_GraphicsAllocateArena(3*sizeof(G3NativeVertex),HG_VERTEX_ARENA));
        auto *draw=static_cast<HG_G3Draw *>(HG_GraphicsAllocateArena(sizeof(HG_G3Draw),HG_DRAW_ARENA));
        assert(vertices&&draw);std::memset(vertices,0,3*sizeof(*vertices));
        const int xy[3][2]={{-3072,-3072},{3072,-3072},{0,3072}};
        for(unsigned i=0;i<3;++i) {
            vertices[i].position[0]=xy[i][0];vertices[i].position[1]=xy[i][1];vertices[i].position[3]=4096;
            for(auto &c:vertices[i].color)c=31;
        }
        *draw={0,3,(31u<<16)|(8u<<24),0,0,0xbfff0000,0,0};
        auto *registers=HG_G3BeginSharedRegisters();assert(registers);*registers={};
        registers->clear_color=(31u<<10)|(31u<<16);registers->clear_depth=32767;
        s_reg_G3X_DISP3DCNT=16; // The original AA-enable bit adds no filtering.
        assert(HG_G3SubmitShared(vertices,3,draw,1,sceneVRAM,sizeof sceneVRAM,registers));
        // A native-pixel checkerboard in the lower-screen UI must stay exact.
        for(unsigned y=0;y<192;++y)for(unsigned x=0;x<256;++x) {
            size_t i=((191-y)*256+x)*4;
            storage[4][i]=(x&1)?255:0;storage[4][i+1]=(x&1)?0:255;storage[4][i+2]=0;
        }
        desc.width=1024;desc.height=1536;target=[device newTextureWithDescriptor:desc];assert(target);
        assert(HG_G2BeginFrame(layers));
        for(unsigned y=0;y<192;++y)lines[y].engine[0].display|=8;
        assert(HG_G2EndFrameToTexture(target));
        image.resize(1024*1536*4);
        [target getBytes:image.data() bytesPerRow:1024*4 fromRegion:MTLRegionMake2D(0,0,1024,1536) mipmapLevel:0];
        unsigned detailed=0;
        for(unsigned y=0;y<768;y+=4)for(unsigned x=0;x<1024;x+=4) {
            bool white=false,blue=false;
            for(unsigned yy=0;yy<4;++yy)for(unsigned xx=0;xx<4;++xx) {
                const uint8_t *p=image.data()+((y+yy)*1024+x+xx)*4;
                assert((p[2]==0||p[2]==255) && p[1]==p[2] && p[0]==255 && p[3]==255);
                white|=p[2]==255;blue|=p[2]==0;
            }
            detailed+=white&&blue;
        }
        assert(native?detailed==0:detailed>100);
        for(unsigned x=0;x<1024;++x) {
            const uint8_t *p=image.data()+(800*1024+x)*4;
            assert(p[2]==(((x/4)&1)?255:0) && p[1]==(((x/4)&1)?0:255) && p[0]==0);
        }
        std::printf("PASS display detail: %u native-pixel blocks contain finer geometry, with zero averaged colors and exact UI texels\n",detailed);
        puts("PASS persistent shared compute output -> presentation texture: orientation, nearest scaling, letterboxing, no reallocation/copies");
    }
}
