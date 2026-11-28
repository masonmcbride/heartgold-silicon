"""Optional macOS command resource accounting; never an allocation log. MIT."""
from pathlib import Path
import re
import sys

FIELDS = {
    'maximum resident set size': 'peak_rss_bytes',
    'peak memory footprint': 'peak_footprint_bytes',
    'instructions retired': 'instructions_retired',
    'cycles elapsed': 'cycles',
    'page reclaims': 'minor_faults',
    'page faults': 'major_faults',
    'voluntary context switches': 'voluntary_context_switches',
    'involuntary context switches': 'involuntary_context_switches',
    'block input operations': 'block_reads',
    'block output operations': 'block_writes',
}


def instrument(command, output):
    command=list(map(str,command))
    if sys.platform!='darwin' or not Path('/usr/bin/time').is_file():
        return command,None
    output=Path(output);output.parent.mkdir(parents=True,exist_ok=True)
    return ['/usr/bin/time','-l','-o',str(output),*command],output


def read(path):
    if path is None:
        return dict(available=False,reason='macOS resource accounting unavailable')
    try:
        raw=Path(path).read_text()
    except OSError as error:
        return dict(available=False,reason=str(error))
    values={}
    for number,label in re.findall(r'^\s*(\d+)\s+([^\n]+?)\s*$',raw,re.M):
        if label in FIELDS:values[FIELDS[label]]=int(number)
    cpu=re.search(r'([\d.]+) real\s+([\d.]+) user\s+([\d.]+) sys',raw)
    if cpu:
        values.update(time_tool_wall_seconds=float(cpu[1]),cpu_user_seconds=float(cpu[2]),cpu_system_seconds=float(cpu[3]))
    if not values:
        return dict(available=False,reason='No resource counters were recorded',raw=raw)
    try:
        Path(path).unlink()
    except OSError:
        pass  # Cleanup must not change a successful command's status.
    return dict(available=True,source='/usr/bin/time -l',values=values,
                allocation_events_recorded=False,
                scope='OS command resource accounting; instruction/cycle counters can exclude descendants and are not whole-process-tree totals; memory peaks are not simultaneous process-tree totals; CPU times have the precision printed by time')
