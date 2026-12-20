# -*- coding: utf-8 -*-
# =====================================================================
#  settings.py —— 阅读设置 + 多书签的存取 (纯数据层, 不画屏幕)
#
#  为什么不塞进 main.py: main.py 已经 1800+ 行 62KB, 再往里加会越来越难维护。
#  这个模块只做"读文件 / 写文件 / 校验", 界面在 main.py 里画。
#
#  设置文件 /sd/settings.txt  每行 "键=值", 例:
#      gap=1
#      night=0
#      kswap=0
#
#  书签文件 /sd/bookmarks.txt 每行 4 段, 用 | 分隔:
#      <路径>|<字节偏移>|<备注>|<时间>
#      例: /sd/jjj/001-020/005.txt|1368|第5页|2026-11-27 20:41
#      备注里不能有 | 和换行(写入时会替换掉)
# =====================================================================

VER = 29          # 必须和 cfg.py / disp.py / main.py / fatdir.py 一致

import os

from cfg import SETTINGS, SETTING_LABELS, LIB_ROOT

MAX_BOOKMARKS = 60          # 最多存这么多条(每条约 60 字节, 总共 ~4KB)

SETTINGS_FILE = LIB_ROOT + "/settings.txt"
BOOKMARKS_FILE = LIB_ROOT + "/bookmarks.txt"

# 运行期当前设置: 键 -> 下标
_values = {}

# 书签缓存: [(path, offset, note, time_str), ...]
_marks = None


# =====================================================================
#  设置
# =====================================================================
def _defaults():
    d = {}
    for key, _label, choices, dflt in SETTINGS:
        # dflt 是下标(不是值), 取 choices[dflt] 当初始值
        d[key] = choices[dflt] if 0 <= dflt < len(choices) else choices[0]
    return d


def load_settings():
    """读 /sd/settings.txt, 失败的项用默认值。打开书前调用一次即可。"""
    global _values
    vals = _defaults()
    try:
        f = open(SETTINGS_FILE, 'r')
        try:
            text = f.read()
        finally:
            f.close()
        for line in text.split('\n'):
            line = line.strip()
            if not line or line[0] == '#':
                continue
            i = line.find('=')
            if i <= 0:
                continue
            key = line[:i].strip()
            val = line[i + 1:].strip()
            if key not in vals:
                continue
            try:
                iv = int(val)
            except Exception:
                continue
            if iv in _choices_of(key):
                vals[key] = iv
    except Exception:
        pass                      # 没有文件 / SD 没挂载: 就用默认值
    _values = vals
    return vals


def save_settings():
    """把当前设置写回 /sd/settings.txt。返回是否成功。"""
    lines = []
    for key, _label, _choices, _dflt in SETTINGS:
        lines.append("%s=%d" % (key, _values.get(key, 0)))
    try:
        f = open(SETTINGS_FILE, 'w')
        try:
            f.write("\n".join(lines))
            f.write("\n")
        finally:
            f.close()
        return True
    except Exception as e:
        print("save settings failed:", repr(e))
        return False


def _choices_of(key):
    for k, _l, choices, _d in SETTINGS:
        if k == key:
            return choices
    return ()


def get(key, dflt=0):
    """取某项设置的值(已经是"值"不是下标)。"""
    v = _values.get(key)
    return dflt if v is None else v


def set_value(key, value):
    """直接设成某个值; 不在可选范围里就忽略。返回是否改了。"""
    if value in _choices_of(key):
        if _values.get(key) != value:
            _values[key] = value
            return True
    return False


def cycle(key, step=1):
    """把某项设置轮转到下一个可选值, 返回新值。"""
    choices = _choices_of(key)
    if not choices:
        return 0
    cur = _values.get(key, choices[0])
    try:
        i = choices.index(cur)
    except ValueError:
        i = 0
    i = (i + step) % len(choices)
    _values[key] = choices[i]
    return choices[i]


def label_of(key, value=None):
    """取某项设置的显示文字(GB2312 字节)。"""
    labels = SETTING_LABELS.get(key)
    if not labels:
        return b"?"
    choices = _choices_of(key)
    if value is None:
        value = _values.get(key, choices[0] if choices else 0)
    try:
        i = choices.index(value)
    except ValueError:
        i = 0
    if 0 <= i < len(labels):
        return labels[i]
    return b"?"


def is_night():
    return get("night", 0) == 1


def is_key_swapped():
    return get("kswap", 0) == 1


def gap_px():
    """行间距要额外加多少像素。"""
    from cfg import GAP_PX
    v = get("gap", 0)
    if 0 <= v < len(GAP_PX):
        return GAP_PX[v]
    return 0


# =====================================================================
#  多书签
# =====================================================================
def _sanitize(s):
    """去掉会破坏文件格式的字符(| 和换行)。"""
    out = []
    for ch in s:
        if ch in ('|', '\n', '\r'):
            out.append(' ')
        else:
            out.append(ch)
    return "".join(out)


def load_marks(force=False):
    """读书签列表(带缓存)。返回 [(path, offset, note, time_str), ...]"""
    global _marks
    if _marks is not None and not force:
        return _marks
    marks = []
    try:
        f = open(BOOKMARKS_FILE, 'r')
        try:
            text = f.read()
        finally:
            f.close()
        for line in text.split('\n'):
            line = line.strip()
            if not line:
                continue
            parts = line.split('|')
            if len(parts) < 2:
                continue
            path = parts[0].strip()
            try:
                off = int(parts[1].strip())
            except Exception:
                continue
            if not path or off < 0:
                continue
            note = parts[2].strip() if len(parts) > 2 else ""
            when = parts[3].strip() if len(parts) > 3 else ""
            marks.append((path, off, note, when))
    except Exception:
        pass                      # 没有文件就是空列表
    _marks = marks
    return marks


def save_marks():
    """写回书签文件。返回是否成功。"""
    global _marks
    if _marks is None:
        return True
    lines = []
    for path, off, note, when in _marks:
        lines.append("%s|%d|%s|%s" % (path, off, _sanitize(note), _sanitize(when)))
    try:
        f = open(BOOKMARKS_FILE, 'w')
        try:
            f.write("\n".join(lines))
            if lines:
                f.write("\n")
        finally:
            f.close()
        return True
    except Exception as e:
        print("save bookmarks failed:", repr(e))
        return False


def add_mark(path, offset, note):
    """在当前位置加一个书签。同一路径 + 偏移只保留一条(去重)。
       超过 MAX_BOOKMARKS 就丢掉最旧的。返回是否新增。

       ⚠ 新书签直接插到最前面, 不靠排序: 板子 RTC 没校准过时所有书签的
         时间字符串都一样(2000-01-01), 排序比不出先后会把顺序弄乱。"""
    marks = load_marks()
    for i in range(len(marks)):
        if marks[i][0] == path and marks[i][1] == offset:
            return False                  # 已经存过了
    when = _now_str()
    marks.insert(0, (path, offset, note, when))
    while len(marks) > MAX_BOOKMARKS:
        marks.pop()                       # 超上限丢最旧的(在最后)
    save_marks()
    return True


def del_mark(idx):
    """删掉第 idx 条书签。返回是否删了。"""
    marks = load_marks()
    if 0 <= idx < len(marks):
        marks.pop(idx)
        save_marks()
        return True
    return False


def clear_marks():
    global _marks
    _marks = []
    save_marks()


def _now_str():
    """当前时间 "YYYY-MM-DD HH:MM"。RTC 没设置时就返回空串。"""
    try:
        import time
        t = time.localtime()
        return "%04d-%02d-%02d %02d:%02d" % (t[0], t[1], t[2], t[3], t[4])
    except Exception:
        return ""


def marks_for(path=None):
    """取书签; 给了 path 就只返回那本书的。"""
    marks = load_marks()
    if path is None:
        return marks
    return [m for m in marks if m[0] == path]
