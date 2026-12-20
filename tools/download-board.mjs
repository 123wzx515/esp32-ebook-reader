// 从板子下载文件到电脑（走 raw REPL，分块读）
import { SerialPort } from 'serialport'
import { writeFile } from 'node:fs/promises'

const PORT = 'COM7'
const CTRL_C = 0x03, CTRL_D = 0x04, CTRL_A = 0x01, CTRL_B = 0x02
const sleep = ms => new Promise(r => setTimeout(r, ms))

async function openPort(path, baud = 115200) {
  const p = new SerialPort({ path, baudRate: baud, autoOpen: false })
  await new Promise((res, rej) => p.open(err => (err ? rej(err) : res())))
  return p
}
const closePort = p => new Promise(r => p.close(() => r()))

function readIdle(port, idleMs = 120, maxMs = 8000) {
  return new Promise(resolve => {
    const chunks = []
    let quiet = null, hard = null, settled = false
    const cleanup = () => { clearTimeout(quiet); clearTimeout(hard); port.removeListener('data', onData) }
    const finish = () => { if (settled) return; settled = true; cleanup(); resolve(Buffer.concat(chunks).toString('latin1')) }
    const onData = d => { chunks.push(d); clearTimeout(quiet); quiet = setTimeout(finish, idleMs) }
    port.on('data', onData)
    quiet = setTimeout(finish, idleMs)
    hard = setTimeout(finish, maxMs)
  })
}

async function syncRepl(port) {
  port.write(Buffer.from([CTRL_C])); await sleep(80)
  port.write(Buffer.from([CTRL_C])); await sleep(80)
  await readIdle(port, 100, 800)
  port.write(Buffer.from('\r')); await readIdle(port, 100, 800)
}

async function runRaw(port, code, timeoutMs = 30000) {
  port.write(Buffer.from([CTRL_A]))
  const hello = await readIdle(port, 100, 1500)
  if (!hello.includes('raw REPL')) {
    port.write(Buffer.from('\r')); await readIdle(port, 100, 800)
    port.write(Buffer.from([CTRL_A])); await readIdle(port, 100, 1500)
  }
  port.write(Buffer.from(code + '\r' + String.fromCharCode(CTRL_D)))
  let out = ''
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    out += await readIdle(port, 150, 3000)
    if ((out.split('\x04').length - 1) >= 2) break
  }
  port.write(Buffer.from([CTRL_B])); await readIdle(port, 80, 500)
  const end = out.indexOf('\x04\x04')
  const body = end >= 0 ? out.slice(0, end) : out
  const sep = body.indexOf('\x04')
  if (sep < 0) return { ok: body.startsWith('OK'), out: body.replace(/^OK/, ''), err: '' }
  return {
    ok: body.slice(0, sep).startsWith('OK'),
    out: body.slice(0, sep).replace(/^OK/, ''),
    err: body.slice(sep + 1),
  }
}

/** 下载板上的文件到本地 */
async function download(port, remote, local) {
  // 先取大小
  const st = await runRaw(port, `import os\nprint(os.stat(${JSON.stringify(remote)})[6])`)
  const size = Number(st.out.trim())
  if (!Number.isFinite(size) || size < 0) throw new Error(`拿不到 ${remote} 的大小: ${st.out.trim()}`)

  const CHUNK = 2048
  const parts = []
  for (let off = 0; off < size; off += CHUNK) {
    const code =
      `f=open(${JSON.stringify(remote)},'rb')\n` +
      `f.seek(${off})\n` +
      `b=f.read(${CHUNK})\n` +
      `f.close()\n` +
      `print(b.hex())`
    const r = await runRaw(port, code)
    const hex = r.out.trim().replace(/[\r\n]/g, '')
    if (!/^[0-9a-f]*$/i.test(hex)) throw new Error(`第 ${off} 块返回异常: ${hex.slice(0, 60)}`)
    parts.push(Buffer.from(hex, 'hex'))
    if ((off / CHUNK) % 16 === 15) {
      process.stdout.write(`  ${Math.min(off + CHUNK, size)} / ${size}\n`)
    }
    await sleep(10)
  }
  const buf = Buffer.concat(parts)
  if (buf.length !== size) throw new Error(`大小不符: 收到 ${buf.length}, 应为 ${size}`)
  await writeFile(local, buf)
  return buf.length
}

const port = await openPort(PORT)
try {
  await syncRepl(port)
  const W = 'C:/Users/123wzx/Documents/deepseek-harness/esp32/backup-board'
  for (const [remote, local] of [
    ['/HZK16', `${W}/HZK16`],
    ['/ASC16', `${W}/ASC16`],
    ['/lib/sdcard.py', `${W}/sdcard.py`],
  ]) {
    process.stdout.write(`下载 ${remote} ...\n`)
    const n = await download(port, remote, local)
    process.stdout.write(`  ✓ ${local}  ${n} 字节\n`)
  }
  console.log('\n全部下载完成')
} finally {
  await closePort(port)
}
