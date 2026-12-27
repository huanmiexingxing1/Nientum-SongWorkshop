# -*- coding: utf-8 -*-
"""生成内置场景预设 JSON（data/templates/scenes）"""
import os, json
APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(APP, 'data', 'templates', 'scenes')
os.makedirs(OUT, exist_ok=True)


def L(kind, sprite, **kw):
    d = {'kind': kind, 'sprite': sprite}
    d.update(kw)
    return d


def write(pid, name, desc, tags, bg, terrain, bgScroll, layers, bgBreathing=True, needFgLayer=True):
    obj = {'id': pid, 'name': name, 'desc': desc, 'tags': tags, 'background': bg, 'terrain': terrain,
           'bgScroll': bgScroll, 'bgBreathing': bgBreathing, 'needFgLayer': needFgLayer, 'layers': layers,
           'builtin': True}
    with open(os.path.join(OUT, pid + '.json'), 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    print('preset', pid, 'layers', len(layers))


# 1) 海底花海（天ノ弱 同款，通用配置版）
write('ocean_flower', '海底花海（天ノ弱同款）',
      '日光穿透的深海花海：顶部垂挂海带、底部摇曳海草、上升气泡、水母与游鱼、柔光星芒与斜射光柱',
      '海底,海草,花海,治愈,幻想,蓝色,水母,气泡', 'ocean_flower', 'ocean_sand', 0.65, [
          L('ray', 'ray', count=4, xMin=-6.8, xMax=4.8, y=1.8, scaleMin=1.3, scaleMax=2.0, alphaMin=0.28, alphaMax=0.42, rot=3, rotJitter=9, color='#d6f5ff', order=2),
          L('glow', 'glow_soft', count=16, spreadY=True, xMin=-9.2, xMax=9.2, yMin=-4.5, yMax=4.8, scaleMin=0.10, scaleMax=0.32, alphaMin=0.22, alphaMax=0.46, riseSpeed=0.08, order=4, color='#cfefff'),
          L('sparkle', 'sparkle', count=16, spreadY=True, xMin=-9.2, xMax=9.2, yMin=-4.2, yMax=4.8, scaleMin=0.05, scaleMax=0.14, alphaMin=0.55, alphaMax=0.95, order=7, color='#e8fbff'),
          L('rise', 'bubble', count=24, xMin=-9.2, xMax=9.2, y=-4.8, yJitter=0.2, scaleMin=0.14, scaleMax=0.32, alphaMin=0.30, alphaMax=0.62, riseSpeed=0.35, swayAmp=0.35, swayFreq=0.8, order=9),
          L('drift', 'petal', count=12, spreadY=True, xMin=-9.2, xMax=9.2, yMin=-4.2, yMax=4.2, scaleMin=0.14, scaleMax=0.26, alphaMin=0.30, alphaMax=0.55, vx=-0.32, vy=-0.04, rotSpeed=22, order=9, color='#ffe2f0'),
          L('rise', 'jellyfish', count=6, xMin=-8.5, xMax=8.5, y=-4.8, yJitter=0.2, scaleMin=0.35, scaleMax=0.70, alphaMin=0.42, alphaMax=0.72, riseSpeed=0.16, swayAmp=0.4, swayFreq=0.6, order=11),
          L('drift', 'fish', count=8, spreadY=True, xMin=-9, xMax=9, yMin=-2.8, yMax=1.2, scaleMin=0.28, scaleMax=0.50, alphaMin=0.48, alphaMax=0.72, vx=0.55, vy=0.0, rotSpeed=0, order=10),
          L('sway', 'seaweed_a', count=10, xMin=-9.4, xMax=9.4, y=-5.30, yJitter=0.24, scaleMin=0.62, scaleMax=0.95, alphaMin=0.88, alphaMax=1.0, speed=0.80, swayA1=3.2, swayA2=1.4, swayW1=0.75, swayW2=1.45, order=16),
          L('sway', 'seaweed_b', count=7, xMin=-9.0, xMax=9.0, y=-5.28, yJitter=0.22, scaleMin=0.66, scaleMax=0.92, alphaMin=0.82, alphaMax=0.95, speed=0.85, swayA1=2.8, swayA2=1.2, swayW1=0.8, swayW2=1.5, order=17, color='#ffe4f4'),
          L('sway', 'seaweed_a', pivot='bottom', flipY=True, count=10, xMin=-9.2, xMax=9.2, y=5.22, yJitter=0.14, scaleMin=0.42, scaleMax=0.68, alphaMin=0.82, alphaMax=0.96, speed=1.05, swayA1=2.2, swayA2=1.0, swayW1=0.7, swayW2=1.3, order=15, color='#e6f8ff'),
          L('sway', 'fg_kelp', layer='front', count=4, xMin=-8.8, xMax=8.8, y=-5.80, yJitter=0.20, scaleMin=0.45, scaleMax=0.62, alphaMin=0.42, alphaMax=0.60, speed=1.45, swayA1=3.4, swayA2=1.4, order=56, color='#c2e6fa'),
      ])

# 2) 死別：暮夏神社·蝉鸣·离别
write('dusk_sibetsu', '暮夏神社·死别',
      '按《死別》风格定制：暮夏傍晚神社参道，橙蓝暮色、枯向日葵、红色彼岸花与飘落蝉翼、上浮暖色火星，缓慢怀旧的滚动节奏',
      '暮夏,夏日,蝉鸣,黄昏,神社,和风,离别,忧伤,彼岸花,死别,向日葵', 'dusk_sibetsu', 'rose_sand', 0.38, [
          L('ray', 'ray', count=3, xMin=-6.2, xMax=2.6, y=1.8, scaleMin=1.4, scaleMax=1.9, alphaMin=0.16, alphaMax=0.28, rot=4, rotJitter=7, color='#ffd6a0', order=2),
          L('glow', 'glow_gold', count=14, spreadY=True, xMin=-9, xMax=9, yMin=-4.2, yMax=4.5, scaleMin=0.10, scaleMax=0.32, alphaMin=0.18, alphaMax=0.38, riseSpeed=0.04, order=4, color='#ffe2b0'),
          L('sparkle', 'sparkle', count=10, spreadY=True, xMin=-9, xMax=9, yMin=-4.2, yMax=4.5, scaleMin=0.04, scaleMax=0.12, alphaMin=0.45, alphaMax=0.80, order=6, color='#ffe4b0'),
          L('drift', 'cicada_wing', count=8, spreadY=True, xMin=-9, xMax=9, yMin=-3.4, yMax=4.2, scaleMin=0.16, scaleMax=0.30, alphaMin=0.45, alphaMax=0.74, vx=-0.45, vy=0.10, rotSpeed=30, order=9, color='#ffe9cc'),
          L('drift', 'petal_red', count=14, spreadY=True, xMin=-9, xMax=9, yMin=-4.2, yMax=4.2, scaleMin=0.14, scaleMax=0.26, alphaMin=0.42, alphaMax=0.70, vx=-0.36, vy=-0.05, rotSpeed=26, order=9),
          L('rise', 'ember', count=18, xMin=-9.0, xMax=9.0, y=-4.8, yJitter=0.15, scaleMin=0.07, scaleMax=0.17, alphaMin=0.50, alphaMax=0.88, riseSpeed=0.28, swayAmp=0.28, swayFreq=0.9, order=10),
          L('sway', 'sunflower', count=6, xMin=-8.8, xMax=8.8, y=-5.32, yJitter=0.24, scaleMin=0.42, scaleMax=0.62, alphaMin=0.86, alphaMax=0.98, speed=0.72, swayA1=2.2, swayA2=0.9, order=12),
          L('sway', 'spiderlily', count=11, xMin=-9.2, xMax=9.2, y=-5.26, yJitter=0.22, scaleMin=0.46, scaleMax=0.70, alphaMin=0.88, alphaMax=1.0, speed=0.80, swayA1=3.2, swayA2=1.4, order=14),
          L('sway', 'spiderlily', layer='front', count=3, xMin=-7.8, xMax=7.8, y=-5.65, yJitter=0.15, scaleMin=0.52, scaleMax=0.72, alphaMin=0.30, alphaMax=0.44, speed=1.25, swayA1=3.2, swayA2=1.3, order=56, color='#d9a8a0'),
      ])

# 3) 君に会えた日：晴空教室
write('classroom_kimi', '晴空教室·君に会えた日',
      '按《君に会えた日》风格定制：夏日午后教室、青绿窗帘与清透青空，樱花瓣与青蓝光尘飘过，垂落樱花枝、明亮光束，轻快温柔的滚动节奏',
      '青春,教室,晴空,窗帘,樱花,心动,清爽,日常,温柔,恋爱,君に会えた日', 'classroom_kimi', 'sakura_light', 0.48, [
          L('ray', 'ray', count=4, xMin=-7.0, xMax=4.2, y=1.8, scaleMin=1.35, scaleMax=1.9, alphaMin=0.18, alphaMax=0.32, rot=4, rotJitter=8, color='#e8fff9', order=2),
          L('glow', 'glow_cyan', count=16, spreadY=True, xMin=-9, xMax=9, yMin=-4.2, yMax=4.6, scaleMin=0.09, scaleMax=0.28, alphaMin=0.16, alphaMax=0.36, riseSpeed=0.05, order=4),
          L('sparkle', 'sparkle', count=18, spreadY=True, xMin=-9, xMax=9, yMin=-4.2, yMax=4.6, scaleMin=0.045, scaleMax=0.13, alphaMin=0.50, alphaMax=0.90, order=6, color='#f2ffff'),
          L('drift', 'sakura_petal', count=26, spreadY=True, xMin=-9, xMax=9, yMin=-4.3, yMax=4.4, scaleMin=0.11, scaleMax=0.25, alphaMin=0.52, alphaMax=0.88, vx=-0.42, vy=-0.09, rotSpeed=30, order=8),
          L('sway', 'sakura_cluster', count=6, xMin=-8.8, xMax=8.8, y=-5.28, yJitter=0.20, scaleMin=0.52, scaleMax=0.76, alphaMin=0.86, alphaMax=0.96, speed=0.80, swayA1=2.4, swayA2=1.0, order=12),
          L('sway', 'sakura_branch', pivot='top', count=5, xMin=-8.2, xMax=8.2, y=5.18, yJitter=0.10, scaleMin=0.60, scaleMax=0.86, alphaMin=0.88, alphaMax=0.96, speed=1.0, swayA1=2.0, swayA2=0.9, order=13),
          L('sway', 'sakura_cluster', layer='front', count=2, xMin=-7.5, xMax=7.5, y=-5.55, yJitter=0.15, scaleMin=0.58, scaleMax=0.72, alphaMin=0.26, alphaMax=0.40, speed=1.2, swayA1=3.0, swayA2=1.2, order=56, color='#fff0f5'),
      ])

# 4) 星夜草原
write('starry_meadow', '星夜草原',
      '银河下的高山草原与湖面倒影：冰蓝跑道、金色星星与白羽飘落、青蓝柔光与星芒',
      '星空,银河,治愈,梦幻,宁静,夜晚,星夜,羽毛', 'starry_meadow', 'ice_blue', 0.32, [
          L('ray', 'ray', count=2, xMin=-5.5, xMax=3.5, y=1.8, scaleMin=1.3, scaleMax=1.8, alphaMin=0.10, alphaMax=0.20, rot=2, rotJitter=6, color='#bcd8ff', order=2),
          L('glow', 'glow_cyan', count=18, spreadY=True, xMin=-9, xMax=9, yMin=-4.2, yMax=4.6, scaleMin=0.10, scaleMax=0.34, alphaMin=0.18, alphaMax=0.40, riseSpeed=0.05, order=4, color='#d4e8ff'),
          L('sparkle', 'sparkle', count=22, spreadY=True, xMin=-9, xMax=9, yMin=-4.2, yMax=4.6, scaleMin=0.05, scaleMax=0.14, alphaMin=0.55, alphaMax=0.95, order=6, color='#fff6cc'),
          L('drift', 'star_gold', count=14, spreadY=True, xMin=-9, xMax=9, yMin=-3.8, yMax=4.4, scaleMin=0.10, scaleMax=0.24, alphaMin=0.52, alphaMax=0.88, vx=-0.16, vy=0.06, rotSpeed=14, order=8),
          L('drift', 'feather', count=6, spreadY=True, xMin=-9, xMax=9, yMin=-3.5, yMax=4.0, scaleMin=0.16, scaleMax=0.28, alphaMin=0.42, alphaMax=0.70, vx=-0.28, vy=-0.05, rotSpeed=18, order=8, color='#eef4ff'),
          L('sway', 'sakura_cluster', count=5, xMin=-8.6, xMax=8.6, y=-5.28, yJitter=0.2, scaleMin=0.46, scaleMax=0.66, alphaMin=0.72, alphaMax=0.88, speed=0.75, swayA1=2.4, swayA2=1.0, order=12, color='#cfe0ff'),
      ])

# 5) 黄昏海滨
write('sunset_coast', '黄昏海滨',
      '晚霞中的海滨坡道与归航渔船：暖金柔光、橘粉花瓣与秋叶、轻缓海草摇曳',
      '黄昏,海边,晚霞,怀旧,温暖,治愈,海滨,夕阳', 'sunset_coast', 'ocean_sand', 0.55, [
          L('ray', 'ray', count=3, xMin=-6.5, xMax=3.5, y=1.8, scaleMin=1.3, scaleMax=1.9, alphaMin=0.18, alphaMax=0.30, rot=4, rotJitter=8, color='#ffd0a0', order=2),
          L('glow', 'glow_gold', count=16, spreadY=True, xMin=-9, xMax=9, yMin=-4.2, yMax=4.6, scaleMin=0.10, scaleMax=0.32, alphaMin=0.18, alphaMax=0.40, riseSpeed=0.05, order=4),
          L('sparkle', 'sparkle', count=10, spreadY=True, xMin=-9, xMax=9, yMin=-4.2, yMax=4.6, scaleMin=0.04, scaleMax=0.12, alphaMin=0.45, alphaMax=0.82, order=6, color='#ffe4b8'),
          L('drift', 'petal', count=16, spreadY=True, xMin=-9, xMax=9, yMin=-4.2, yMax=4.2, scaleMin=0.14, scaleMax=0.28, alphaMin=0.40, alphaMax=0.72, vx=-0.36, vy=-0.05, rotSpeed=22, order=8, color='#ffe2d0'),
          L('drift', 'leaf_gold', count=8, spreadY=True, xMin=-9, xMax=9, yMin=-4.0, yMax=4.0, scaleMin=0.14, scaleMax=0.26, alphaMin=0.42, alphaMax=0.72, vx=-0.34, vy=-0.08, rotSpeed=24, order=8),
          L('sway', 'seaweed_a', count=6, xMin=-9.2, xMax=9.2, y=-5.30, yJitter=0.24, scaleMin=0.55, scaleMax=0.82, alphaMin=0.78, alphaMax=0.92, speed=0.78, swayA1=2.8, swayA2=1.2, order=14, color='#ffe0c4'),
          L('sway', 'seaweed_b', count=5, xMin=-9.0, xMax=9.0, y=-5.28, yJitter=0.22, scaleMin=0.58, scaleMax=0.82, alphaMin=0.74, alphaMax=0.90, speed=0.82, swayA1=2.6, swayA2=1.0, order=15, color='#ffe8d4'),
      ])

# 6) 霓虹雨夜
write('neon_rain', '霓虹雨夜',
      '赛博朋克雨夜街道：蓝紫霓虹反光、斜落雨丝、缓慢旋转的黄铜齿轮、暗红赛道、垂链与霓虹星芒',
      '赛博,霓虹,雨夜,都市,科技,动感,未来,机械,齿轮', 'neon_rain', 'rose_sand', 0.75, [
          L('ray', 'ray', count=2, xMin=-5.5, xMax=2.5, y=1.9, scaleMin=1.3, scaleMax=1.7, alphaMin=0.10, alphaMax=0.18, rot=2, rotJitter=6, color='#9adfff', order=2),
          L('glow', 'glow_cyan', count=16, spreadY=True, xMin=-9, xMax=9, yMin=-4.2, yMax=4.6, scaleMin=0.10, scaleMax=0.34, alphaMin=0.18, alphaMax=0.42, riseSpeed=0.04, order=4, color='#88ccff'),
          L('sparkle', 'sparkle', count=14, spreadY=True, xMin=-9, xMax=9, yMin=-4.2, yMax=4.6, scaleMin=0.04, scaleMax=0.12, alphaMin=0.50, alphaMax=0.90, order=6, color='#ff9be8'),
          L('drift', 'rain', count=42, spreadY=True, xMin=-9.5, xMax=9.5, yMin=-4.6, yMax=4.6, scaleMin=0.28, scaleMax=0.55, alphaMin=0.24, alphaMax=0.55, vx=-1.1, vy=-5.2, rotSpeed=0, order=9, color='#cfe6ff'),
          L('drift', 'gear', count=4, spreadY=True, xMin=-8.5, xMax=8.5, yMin=-2.8, yMax=3.6, scaleMin=0.18, scaleMax=0.34, alphaMin=0.50, alphaMax=0.76, vx=-0.22, vy=0.03, rotSpeed=14, order=8, color='#c8b8ff'),
          L('sway', 'chain', pivot='top', count=4, xMin=-8.0, xMax=8.0, y=5.16, yJitter=0.10, scaleMin=0.55, scaleMax=0.85, alphaMin=0.62, alphaMax=0.82, speed=0.9, swayA1=2.0, swayA2=0.8, order=13, color='#c9c0e0'),
      ])

print('done')