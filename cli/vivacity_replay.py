"""ASCII views of recorded MuJoCo frames. No simulated motion is generated here."""
from bisect import bisect_right
import json
import os
import re
import shutil
import sys
import time
from urllib.parse import quote

from vivacity_cli import IDENTIFIER, MAX_ARCHIVE, number, safe_text, state_path

CACHE_VERSION = 'vivacity.ascii-replay/1.0'
LINK = re.compile(r'link[0-7]')


def point(value):
    if isinstance(value, list) and len(value) == 3 and all(
        number(coord) is not None and abs(coord) < 1e6 for coord in value
    ):
        return value
    return None


def sample_frames(raw_frames):
    if not isinstance(raw_frames, list):
        return []
    frames = []
    # Keep endpoints and bound terminal work for long archived trials.
    stride = max(1, (len(raw_frames) + 599) // 600)
    selected = raw_frames[::stride]
    if selected and selected[-1] is not raw_frames[-1]:
        selected.append(raw_frames[-1])
    for raw in selected:
        if not isinstance(raw, dict) or number(raw.get('time')) is None:
            continue
        if frames and raw['time'] < frames[-1]['time']:
            continue
        bones = {}
        fingers = []
        body_transforms = raw.get('body_transforms')
        for body in body_transforms if isinstance(body_transforms, list) else []:
            if isinstance(body, dict) and isinstance(body.get('name'), str):
                name = body['name']
                if name in ('left_finger', 'right_finger') and (finger := point(body.get('position'))):
                    fingers.append(finger)
                if (LINK.fullmatch(name) or name == 'hand') and (position := point(body.get('position'))):
                    bones[name] = position
        links = [bones[name] for name in (*('link'+str(i) for i in range(8)), 'hand') if name in bones]
        target = raw.get('target_pose')
        goal = point(raw.get('placement_position')) or (point(target.get('position')) if isinstance(target, dict) else None)
        tool = point(raw.get('end_effector')) or point(raw.get('clamp_position'))
        obj = point(raw.get('cube_position'))
        cloth = raw.get('vertices')
        vertices = []
        if isinstance(cloth, list):
            vertices = [p for vertex in cloth[::max(1, len(cloth)//60)] if (p:=point(vertex))]
        if not (links or tool or obj or vertices):
            continue
        frames.append({'time': raw['time'], 'phase': safe_text(raw.get('phase'), 50),
                       'links': links, 'fingers': fingers, 'tool': tool, 'object': obj, 'goal': goal, 'cloth': vertices})
    return frames


def prepare(document, *, source, evaluation):
    frames = sample_frames(document)
    if len(frames) < 2 or frames[-1]['time'] <= frames[0]['time']:
        raise ValueError('This result contains no measured trajectory to replay.')
    return {'schema_version': CACHE_VERSION, 'source': safe_text(source, 90), 'frames': frames,
            'success': evaluation.get('success') if isinstance(evaluation, dict) else None}


def cache_path(identifier):
    if not IDENTIFIER.fullmatch(identifier):
        raise ValueError('Invalid experiment ID.')
    return state_path() / 'replays' / (identifier + '.json')


def save(identifier, replay):
    path = cache_path(identifier)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(replay, allow_nan=False, separators=(',', ':')), encoding='utf-8')


def read(path):
    with path.open('rb') as source:
        payload = source.read(MAX_ARCHIVE + 1)
    if len(payload) > MAX_ARCHIVE:
        raise ValueError('Replay file exceeds 16 MiB.')
    replay = json.loads(payload)
    if not isinstance(replay, dict):
        raise ValueError('Invalid replay file.')
    if replay.get('schema_version') == 'vivacity.branch/1.0':
        return prepare(replay.get('recorded_frames'), source='browser branch export', evaluation=replay.get('evaluation'))
    if replay.get('schema_version') != CACHE_VERSION:
        raise ValueError('Choose a Vivacity branch JSON export or a recorded CLI replay.')
    return replay


def fetch(client, path, experiment):
    result = experiment.get('result') or {}
    preferred = result.get('execution_branch_id') or experiment.get('selected_branch_id')
    try:
        replay = client.request(path + '/replay', timeout=40)
    except (OSError, ValueError):
        if not preferred:
            raise
        branch = client.request(path + '/branches/' + quote(str(preferred), safe='') + '/export', timeout=40)
        return prepare(branch.get('recorded_frames'), source='measured branch frames',
                       evaluation=branch.get('evaluation'))
    branches = replay.get('branches', [])
    ordered = sorted(branches, key=lambda branch: branch.get('branch_id') != preferred)
    for branch in ordered:
        if preferred and branch.get('branch_id') != preferred:
            continue
        try:
            return prepare(branch.get('frames'), source=branch.get('source'), evaluation=branch.get('evaluation'))
        except ValueError:
            continue
    raise ValueError('This result contains no measured trajectory to replay.')


def stage(frame):
    phase = safe_text(frame.get('phase'), 50).lower()
    return {
        'initializing': 'READY', 'descend': 'LOWER TO OBJECT', 'close': 'GRIP OBJECT',
        'lift': 'LIFT OBJECT', 'transport': 'TRANSFER TO DESTINATION', 'lower': 'LOWER TO TABLE',
        'release': 'RELEASE OBJECT', 'retract': 'RETRACT ARM', 'evaluating': 'VERIFY PLACEMENT',
    }.get(phase, phase.replace('_', ' ').upper() or 'MEASURED MOTION')


def blend_frame(first, second, fraction):
    def blend(a, b):
        return [x + (y-x)*fraction for x, y in zip(a, b)] if a and b else a

    result = dict(first)
    for key in ('tool', 'object', 'goal'):
        result[key] = blend(first[key], second[key])
    for key in ('links', 'fingers', 'cloth'):
        a, b = first.get(key, []), second.get(key, [])
        result[key] = [blend(p, q) for p, q in zip(a, b)] if len(a) == len(b) else a
    return result


def camera(frames, view, width, height):
    base = frames[0]['links'][0] if frames[0]['links'] else [0, 0, 0]
    points = [p for f in frames for p in
              (*f['links'], *f.get('fingers', []), *f['cloth'], f['tool'], f['object'], f['goal']) if p]

    def projected(p):
        x, y, z = p
        if view == 'xy':
            return x, y
        if view == 'xz':
            return x, z
        return .58*x + .815*y, z + .33*(.815*x - .58*y)

    support = [min(p[0] for p in points)-.06, max(p[0] for p in points)+.07,
               min(p[1] for p in points)-.10, max(p[1] for p in points)+.10]
    left, right, front, back = support
    floor = [[x, y, base[2]] for x, y in ((left, front), (right, front), (right, back), (left, back))]
    projected_points = [projected(p) for p in [*points, *floor]]
    xs, ys = zip(*projected_points)
    center_x, center_y = (min(xs)+max(xs))/2, (min(ys)+max(ys))/2
    x_margin = min(width//6, 13)
    x_scale = (width-2*x_margin)/max(.05, max(xs)-min(xs))
    y_scale = (height-4)/max(.05, max(ys)-min(ys))
    # Character cells vary by terminal. Keep vertical scale consistent and
    # leave wider horizontal separation for the task's pickup and drop markers.
    height_scale = min(x_scale/1.75, y_scale)
    width_scale = min(x_scale, height_scale*3.3)

    def pixel(p):
        x, y = projected(p)
        return round(width/2+(x-center_x)*width_scale), round((height-1)/2-(y-center_y)*height_scale)
    return pixel, floor, base


PALETTE = {'steel': '\x1b[97m', 'joint': '\x1b[37m', 'bench': '\x1b[90m',
           'tool': '\x1b[96m', 'box': '\x1b[93m', 'goal': '\x1b[92m', 'trail': '\x1b[94m'}


def render_scene(frame, pixel, floor, base, width, height, trace, pickup, *, color):
    cells = [[' ']*width for _ in range(height)]
    palette = [['']*width for _ in range(height)]

    def mark(x, y, symbol, style):
        if 0 <= x < width and 0 <= y < height:
            cells[y][x], palette[y][x] = symbol, style

    def label(x, y, content, style):
        for offset, glyph in enumerate(content):
            mark(x+offset, y, glyph, style)

    def line(a, b, glyph, style, thickness=0):
        x0, y0 = pixel(a)
        x1, y1 = pixel(b)
        length = max(1, abs(x1-x0), abs(y1-y0))
        for k in range(length+1):
            x = round(x0+(x1-x0)*k/length)
            y = round(y0+(y1-y0)*k/length)
            if thickness:
                for spread in range(-thickness, thickness+1):
                    mark(x+spread, y, ':' if abs(spread)==thickness else glyph, style)
                if abs(x1-x0)>abs(y1-y0):
                    mark(x, y+1, ':', style)
            mark(x, y, glyph, style)

    for first, second in zip(floor, floor[1:]+floor[:1]):
        line(first, second, '.', 'bench')
    for f in (.2, .4, .6, .8):
        a, b, c, d = floor
        x, y = a[0]+(b[0]-a[0])*f, a[1]+(d[1]-a[1])*f
        line([x, a[1], a[2]], [x, d[1], a[2]], '.', 'bench')
        line([a[0], y, a[2]], [b[0], y, a[2]], '.', 'bench')
    for p in trace:
        mark(*pixel(p), '.', 'trail')
    for p in frame['cloth']:
        mark(*pixel(p), ':', 'box')

    if pickup:
        x, y = pixel([pickup[0], pickup[1], base[2]])
        label(x-2, y+1, 'PICK', 'box')
    if frame['goal']:
        x, y = pixel([frame['goal'][0], frame['goal'][1], base[2]] if pickup else frame['goal'])
        label(x-2, y, '[ + ]', 'goal')
        label(x-2, y+1, 'PLACE' if pickup else 'TARGET', 'goal')
    links = frame['links']
    for first, second in zip(links, links[1:]):
        line(first, second, '#', 'steel', thickness=max(1,min(3,height//11)))
    for p in links:
        x, y = pixel(p)
        label(x-1, y, '(@)', 'joint')
    if links:
        x, y = pixel(links[0])
        label(x-2, y, '[===]', 'steel')

    if frame['tool']:
        if links:
            line(links[-1], frame['tool'], '-', 'tool')
        fingers = frame.get('fingers', [])
        for tip in fingers:
            line(frame['tool'], tip, '|', 'tool')
        x, y = pixel(frame['tool'])
        label(x-1, y, '<*>', 'tool')
    if frame['object']:
        x, y = pixel(frame['object'])
        label(x-1, y, '[O]', 'box')

    if not color:
        return [''.join(row) for row in cells]
    rendered = []
    for row, styles in zip(cells, palette):
        line_parts = []
        style = ''
        for glyph, next_style in zip(row, styles):
            if style != next_style:
                style = next_style
                line_parts.append(PALETTE.get(style, '\x1b[39m'))
            line_parts.append(glyph)
        rendered.append(''.join(line_parts) + '\x1b[97m')
    return rendered


def screen(replay, frame, times, index, elapsed, view, width, rows, *, color, geometry=None):
    frames = replay['frames']
    height = max(4, rows-7)
    pixel, floor, base = geometry or camera(frames, view, width, height)
    pickup = next((item['object'] for item in frames if item['object']), None)
    trail = [sample['tool'] for sample in frames[:index+1] if sample['tool']]
    total = times[-1]-times[0]
    percent = min(1., elapsed/total)
    size = max(4, min(width-34, 65))
    filled = round(size*percent)
    status = 'PASS' if replay.get('success') is True else 'FAIL' if replay.get('success') is False else 'UNKNOWN'
    task = 'PICK AND PLACE' if pickup and frame['goal'] else 'CLOTH FOLD' if frame['cloth'] else 'ROBOT REACH'
    source = safe_text(replay.get('source'), 75)
    progress = '='*filled+'-'*(size-filled)
    title = f'VIVACITY / MEASURED REPLAY  {status}  {view.upper()}'
    subtitles = f'{task}  /  {stage(frame)}'
    hud = f'[{progress}] {elapsed:6.3f}/{total:.3f} s'
    meta = f'{source} | recorded frame {index+1}/{len(frames)}'
    legend = '(@) JOINT   <*> GRIPPER   [O] OBJECT   [+] DESTINATION   . PATH'
    text = [title, subtitles, '-'*width, meta]
    tail = ['-'*width, hud, legend]
    fit = lambda line: line.encode('ascii', 'replace').decode()[:width].ljust(width)
    scene = render_scene(frame, pixel, floor, base, width, height, trail, pickup, color=color)
    return '\n'.join([*(fit(line) for line in text), *scene, *(fit(line) for line in tail)])


def play(replay, *, view='iso', speed=1.0, hold=False, fps=24):
    frames = replay.get('frames')
    if not isinstance(frames, list) or len(frames) < 2:
        raise ValueError('This result contains no measured trajectory to replay.')
    times = [f['time'] for f in frames]
    duration = times[-1]-times[0]
    if duration <= 0 or times != sorted(times):
        raise ValueError('Recorded frames must contain increasing simulation time.')
    interactive = sys.stdout.isatty() and os.environ.get('TERM') != 'dumb'
    if interactive and os.name == 'nt':
        os.system('')  # Enable virtual terminal processing.
    if not interactive:
        for index, elapsed in ((0, 0.), (len(frames)-1, duration)):
            print(screen(replay, frames[index], times, index, elapsed, view, 76, 27, color=False))
        return

    color = 'NO_COLOR' not in os.environ
    out = sys.stdout
    period = 1/fps
    started = time.monotonic()
    presentation_time = started
    viewport, geometry = None, None
    theme = '\x1b[97;40m' if color else ''
    out.write('\x1b[?1049h\x1b[?25l'+theme+'\x1b[2J')
    out.flush()
    try:
        while True:
            now = time.monotonic()
            if now < presentation_time:
                time.sleep(presentation_time-now)
                now = time.monotonic()
            elapsed = min(duration, (now-started)*speed)
            absolute = times[0]+elapsed
            index = min(len(frames)-1, bisect_right(times, absolute)-1)
            frame = frames[index]
            if index < len(frames)-1:
                fraction = (absolute-times[index])/(times[index+1]-times[index])
                frame = blend_frame(frame, frames[index+1], fraction)
            size = shutil.get_terminal_size((100, 32))
            width, rows = max(16, size.columns-1), max(11, size.lines-1)
            if viewport != (width, rows):
                viewport = (width, rows)
                geometry = camera(frames, view, width, max(4, rows-7))
                out.write('\x1b[2J')
            image = screen(replay, frame, times, index, elapsed, view, width, rows, color=color, geometry=geometry)
            out.write('\x1b[H' + image)
            out.flush()
            if elapsed == duration:
                break
            presentation_time = max(presentation_time+period, now)
        if hold:
            out.write('\nPress Enter to close this replay.')
            out.flush()
            try:
                input()
            except EOFError:
                pass
    finally:
        out.write('\x1b[0m\x1b[?25h\x1b[?1049l')
        out.flush()
