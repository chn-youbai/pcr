# -*- coding: utf-8 -*-
"""为每个片段生成中文旁白(edge-tts)并记录时长到 audio_durs.json。"""
import asyncio, json, subprocess, os
import edge_tts
from pcr_segs import SEGS

os.makedirs('audio', exist_ok=True)
VOICE = "zh-CN-XiaoxiaoNeural"


async def one(sg):
    out = f"audio/{sg['id']}.mp3"
    com = edge_tts.Communicate(sg.get('tts', sg['disp']), VOICE, rate="-4%")
    await com.save(out)


async def main():
    for sg in SEGS:
        await one(sg)
        print('ok', sg['id'], flush=True)


asyncio.run(main())
durs = {}
for sg in SEGS:
    out = subprocess.check_output(['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                                   '-of', 'default=nw=1:nk=1', f"audio/{sg['id']}.mp3"]).decode().strip()
    durs[sg['id']] = float(out)
json.dump(durs, open('audio_durs.json', 'w'), indent=1)
print(durs)
