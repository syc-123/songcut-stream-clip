"""Centre-record theme: lyric motion and colours shared by layers and ASS."""
from . import hydrogen

LABEL = (800, 250, 320)

def lyric_motion(lines, seconds, parse_time):
    selected=-1
    for index,line in enumerate(lines):
        if parse_time(line.get("time",0)) > seconds:
            break
        selected=index
    if selected < 0:
        return []
    def ease(value):
        return 1-(1-max(0,min(1,value)))**3
    rows=[]
    for index in range(selected):
        start=parse_time(lines[index].get("time",0))
        end=parse_time(lines[index+1].get("time",0))
        if end <= start or seconds >= end+.3:
            continue
        entered=ease((end-start)/.3)
        exited=ease((seconds-end)/.3)
        rows.append({"line":lines[index],"alpha":entered*(1-exited),
                     "offset":72*(1-entered)*(1-exited)-72*exited})
    current_time=parse_time(lines[selected].get("time",0))
    progress=ease((seconds-current_time)/.3)
    rows.append({"line":lines[selected],"alpha":progress,"offset":72*(1-progress)})
    return rows

def colors(project):
    return hydrogen.display_colors({**project, "hydrogenAppearance":"dark"})

def accent(project):
    sample = colors(project)[1]
    return tuple(min(255, round(v * 2.4 + 65)) for v in sample)
