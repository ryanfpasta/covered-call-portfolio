const f = document.getElementById('f'), t = document.getElementById('t'), msg = document.getElementById('msg'), go = document.getElementById('go');
const q = document.getElementById('q');
const broker = new URLSearchParams(location.search).get('broker') === 'ibkr' ? 'ibkr' : 'questrade';
if (broker === 'ibkr') {
  document.title = document.getElementById('h').textContent = 'Connect Interactive Brokers';
  document.getElementById('intro').textContent = 'Paste your Flex Web Service token and Flex Query ID. They are encrypted and stay on this computer. This can only read your report: it cannot trade.';
  document.getElementById('tl').textContent = 'Flex token';
  document.getElementById('qrow').hidden = false; q.required = true;
}
document.getElementById('x').addEventListener('click', () => window.close());
addEventListener('keydown', e => { if (e.key === 'Escape') window.close(); });
f.addEventListener('submit', async e => {
  e.preventDefault(); go.disabled = true; msg.textContent = 'Connecting…';
  const r = await window.ccpConnect.submit(broker, t.value, q.value);
  if (r.ok) return window.close();
  go.disabled = false; msg.textContent = r.message; t.select();
});
