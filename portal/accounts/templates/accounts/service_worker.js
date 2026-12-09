const offlinePage = `<!doctype html>
<html lang="ja">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>接続できません | SJ業務ポータル</title>
<style>
body { margin: 0; padding: clamp(1.25rem, 5vw, 3rem); background: #f1f3f6; color: #1a2233; font: 1rem/1.65 system-ui, sans-serif; }
main { max-width: 36rem; margin: auto; padding: 1.25rem; background: #fff; border: 1px solid #dce1e8; border-radius: .85rem; }
h1 { margin-top: 0; font-size: clamp(1.35rem, 4vw, 1.8rem); }
a { color: #1f4b87; }
</style>
<main>
  <h1>SJ業務ポータルに接続できません</h1>
  <p>ネットワークに接続してから開き直してください。</p>
  <a href="{% url 'home' %}">ポータルを開く</a>
</main>
</html>`;

self.addEventListener('fetch', (event) => {
  if (event.request.method !== 'GET' || event.request.mode !== 'navigate') return;

  // Always use the network for portal pages. The fallback contains no user data.
  event.respondWith(fetch(event.request, { cache: 'no-store' }).catch(() => new Response(offlinePage, {
    status: 503,
    headers: { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' },
  })));
});
