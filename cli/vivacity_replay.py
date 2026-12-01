"""ASCII views of recorded MuJoCo frames. No simulated motion is generated here."""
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
        body_transforms = raw.get('body_transforms')
        for body in body_transforms if isinstance(body_transforms, list) else []:
            if isinstance(body, dict) and isinstance(body.get('name'), str):
                name = body['name']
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
                       'links': links, 'tool': tool, 'object': obj, 'goal': goal, 'cloth': vertices})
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


def project(frames, axes, width, height):
    a, b = axes
    points = [p for f in frames for p in (*f['links'], *f['cloth'], f['tool'], f['object'], f['goal']) if p]
    bounds = [(min(p[axis] for p in points), max(p[axis] for p in points)) for axis in axes]
    scales = [max(hi-lo, .05) for lo, hi in bounds]

    def pixel(p):
        x = round(2 + (p[a]-bounds[0][0])/scales[0]*(width-5))
        y = round(height-3 - (p[b]-bounds[1][0])/scales[1]*(height-5))
        return x, y
    return pixel


def picture(frame, pixel, trace, width, height):
    grid = [[' ']*width for _ in range(height)]

    def mark(p, symbol):
        x, y = pixel(p)
        grid[y][x] = symbol

    for p in trace:
        mark(p, '.')
    for p in frame['cloth']:
        mark(p, ':')
    links = frame['links']
    for first, second in zip(links, links[1:]):
        x1, y1 = pixel(first)
        x2, y2 = pixel(second)
        steps = max(1, abs(x2-x1), abs(y2-y1))
        for index in range(steps+1):
            x = round(x1 + (x2-x1)*index/steps)
            y = round(y1 + (y2-y1)*index/steps)
            grid[y][x] = '#'
    for p in links:
        mark(p, '+')
    for key, symbol in (('goal', 'X'), ('object', 'O'), ('tool', '*')):
        if frame[key]:
            mark(frame[key], symbol)
    rule = '+'+'-'*width+'+'
    return '\n'.join([rule, *('|' + ''.join(row) + '|' for row in grid), rule])


def play(replay, *, view='xz', speed=1.0, hold=False):
    frames = replay['frames']
    width = max(22, min(68, shutil.get_terminal_size().columns-4))
    height = 16
    pixel = project(frames, (0, 2 if view == 'xz' else 1), width, height)
    source = safe_text(replay.get('source'), 80)
    verdict = 'PASS' if replay.get('success') is True else 'FAIL' if replay.get('success') is False else 'UNKNOWN'
    trace = []
    previous = frames[0]['time']
    interactive = sys.stdout.isatty()
    if interactive and os.name == 'nt':
        # Initialize VT processing in the newly opened Windows console.
        os.system('')
    for index, frame in enumerate(frames, 1):
        if frame['tool']:
            trace.append(frame['tool'])
        simulated = frame['time']-frames[0]['time']
        if interactive:
            time.sleep(min(1., (frame['time']-previous)/speed))
        if interactive or index in (1, len(frames)):
            clear = '\x1b[2J\x1b[H' if interactive else ''
            print(f'{clear}VIVACITY / MEASURED REPLAY  {verdict}  {view.upper()}\n'
                  f'{source} | {simulated:.3f} s | frame {index}/{len(frames)} {safe_text(frame["phase"], 45)}\n'
                  f'{picture(frame, pixel, trace, width, height)}\n'
                  '  + joint   * tool   . path   O object   X target   : cloth', flush=True)
        previous = frame['time']
    if interactive and hold:
        try:
            input('Press Enter to close this replay.')
        except EOFError:
            pass
