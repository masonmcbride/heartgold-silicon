"""One entry point for guarded adaptations of the pinned host SDK."""
import argparse
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from sdk import audio, filesystem, graphics

TRANSFORMS={
    'audio':audio.enhanced,
    'fs-overlay':filesystem.overlay,
    'fs-rom':filesystem.rom,
    'g2-frame':graphics.frame,
    'bg-char-address':graphics.bg_char_address,
    'g3-math':graphics.math,
    'g3-state':graphics.state,
    'g3x':graphics.edge_colors,
}

def write(path,text):
    path.parent.mkdir(parents=True,exist_ok=True)
    if not path.exists() or path.read_text()!=text:path.write_text(text)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kind',choices=TRANSFORMS,required=True)
    parser.add_argument('--input',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--reference-output',type=Path)
    args=parser.parse_args()
    if args.input.resolve()==args.output.resolve():parser.error('Generated output must not overwrite source')
    if args.reference_output and args.kind!='g2-frame':parser.error('Reference output requires g2-frame')
    source=args.input.read_text()
    write(args.output,TRANSFORMS[args.kind](source))
    if args.reference_output:write(args.reference_output,graphics.frame(source,reference=True))

if __name__=='__main__':main()
