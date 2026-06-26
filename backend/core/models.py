from dataclasses import dataclass, field
from typing import Optional

@dataclass
class ActivitySnapshot:
    timestamp:      float
    window_title:   str
    process_name:   str
    browser_url:    Optional[str]
    kb_events_sec:  float
    mouse_delta:    float
    idle_time_sec:  float
    audio_playing:  bool
    bg_distraction: bool = False

@dataclass
class BrowserState:
    url:                  str   = ""
    title:                str   = ""
    tab_id:               Optional[int] = None
    time_on_tab_sec:      float = 0.0
    idle:                 bool  = False
    exam_mode:            bool  = False
    last_updated:         float = 0.0
    # populated from extension browser_update payloads
    tab_count:            int   = 0
    context_switch_rate:  float = 0.0   # switches per last 60s
    total_switches:       int   = 0
