// 从 HZK16 里抽出指定汉字的 16x16 点阵, 输出成 MicroPython 能直接粘贴的代码
// 用法: node tools/mk_hz.js 你好屏幕中文点亮时间测试
//       node tools/mk_hz.js --render 你好      (只渲染出来看, 不输出代码)
const fs = require('fs');

const HZK = process.argv[2] === '--render' ? 'HZK16' : 'HZK16';
const args = process.argv.slice(2);
const renderOnly = args[0] === '--render';
const chars = (renderOnly ? args.slice(1) : args).join('');

if (!fs.existsSync(HZK)) {
  console.error('!! 找不到 HZK16 (要和本脚本同目录, 或用 _check/dump_and_make.js)');
  process.exit(1);
}
const hzk = fs.readFileSync(HZK);

// ---- 汉字 -> GB2312 编码 ----
// HZK16 是按 GB2312 区位的: 区号 0xA1~0xF7, 位号 0xA1~0xFE, 每区 94 字
// 这里反过来: 用 U2G.BIN(Unicode->GB2312) 查表
const U2G = fs.existsSync('U2G.BIN') ? fs.readFileSync('U2G.BIN') : null;
if (!U2G) {
  console.error('!! 找不到 U2G.BIN, 没法把汉字转成 GB2312 编码');
  process.exit(1);
}
// U2G.BIN 格式: 每条 4 字节 = [Unicode 高, Unicode 低, GB 高, GB 低]
const u2g = new Map();
for (let i = 0; i + 3 < U2G.length; i += 4) {
  const uni = (U2G[i] << 8) | U2G[i + 1];
  const gb = (U2G[i + 2] << 8) | U2G[i + 3];
  u2g.set(uni, gb);
}

function glyph(ch) {
  const cp = ch.codePointAt(0);
  if (cp < 0x80) return null;               // ASCII 不走这里
  const gb = u2g.get(cp);
  if (gb === undefined) return null;
  const gb1 = gb >> 8;
  const gb2 = gb & 0xFF;
  const zone = gb1 - 0xA1;
  const pos = gb2 - 0xA1;
  if (zone < 0 || zone > 0x56 || pos < 0 || pos > 93) return null;
  const off = (zone * 94 + pos) * 32;
  if (off + 32 > hzk.length) return null;
  return { gb: [gb1, gb2], data: hzk.slice(off, off + 32) };
}

function render(data) {
  const rows = [];
  for (let r = 0; r < 16; r++) {
    const hi = data[r * 2];
    const lo = data[r * 2 + 1];
    let line = '';
    for (let c = 7; c >= 0; c--) line += (hi >> c) & 1 ? '██' : '  ';
    for (let c = 7; c >= 0; c--) line += (lo >> c) & 1 ? '██' : '  ';
    rows.push(line);
  }
  return rows;
}

let out = [];
let bad = [];
for (const ch of chars) {
  const g = glyph(ch);
  if (!g) {
    bad.push(ch);
    console.log(`!! 「${ch}」找不到点阵 (U2G 里没有或超出 HZK16 范围)`);
    continue;
  }
  const rows = render(g.data);
  console.log(`─── 「${ch}」 GB=0x${g.gb[0].toString(16).toUpperCase()}${g.gb[1].toString(16).toUpperCase()} ───`);
  for (const r of rows) console.log('  ' + r);

  if (!renderOnly) {
    const vals = [];
    for (let i = 0; i < 32; i++) vals.push('0x' + g.data[i].toString(16).toUpperCase().padStart(2, '0'));
    const lines = [];
    for (let i = 0; i < 32; i += 8) {
      lines.push('           ' + vals.slice(i, i + 8).join(', ') + ',');
    }
    out.push(`    "${ch}": (` + '\n' + lines.join('\n') + '\n           ),');
  }
}

if (!renderOnly) {
  console.log('\n\n===== 粘贴到 oled.py 的 FONT_HZ 里 =====\n');
  console.log(out.join('\n'));
}
if (bad.length) {
  console.log('\n!! 没生成的: ' + bad.join(' '));
  process.exit(1);
}
