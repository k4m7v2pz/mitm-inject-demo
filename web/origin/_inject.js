/* 被反向代理注入到页面里的脚本：只做一件事——在右下角画一个浮窗 */
(function () {
  if (window.__injectedByProxy) return;
  window.__injectedByProxy = true;

  var box = document.createElement('div');
  box.id = '__proxy_inject_box';
  box.innerHTML = [
    '<div style="display:flex;align-items:center;gap:8px;margin-bottom:10px">',
    '<span style="width:8px;height:8px;border-radius:50%;background:#4ade80;box-shadow:0 0 8px #4ade80"></span>',
    '<strong style="font-size:14px">这一坨不是我写进 HTML 的</strong>',
    '</div>',
    '<div style="font-size:13px;line-height:1.7;color:#b6bcc8">',
    '这句话由反向代理在传输途中注入。<br>',
    '原点返回的原始 HTML 里没有它。<br>',
    '<span style="color:#7f8b9e;font-size:12px">document.currentScript 来源：',
    '<code id="__proxy_src" style="color:#7fd6a4"></code></span>',
    '</div>',
    '<button id="__proxy_close" style="margin-top:12px;padding:6px 14px;border-radius:8px;border:1px solid #333a48;background:#1d222c;color:#cfd6e2;font-size:12px;cursor:pointer">关掉</button>'
  ].join('');
  box.style.cssText = [
    'position:fixed', 'right:20px', 'bottom:20px', 'z-index:2147483647',
    'width:280px', 'padding:16px', 'border-radius:14px',
    'background:rgba(23,26,33,.94)', 'color:#e8eaed',
    'border:1px solid #2c3342', 'box-shadow:0 12px 40px rgba(0,0,0,.55)',
    'backdrop-filter:blur(10px)',
    'font-family:-apple-system,"PingFang SC",sans-serif',
    'transform:translateY(20px)', 'opacity:0',
    'transition:all .35s cubic-bezier(.22,1,.36,1)'
  ].join(';');

  function mount() {
    document.body.appendChild(box);
    requestAnimationFrame(function () {
      box.style.transform = 'translateY(0)';
      box.style.opacity = '1';
    });
    var src = document.getElementById('__proxy_src');
    if (src) src.textContent = (document.currentScript && document.currentScript.src) || location.origin;
    document.getElementById('__proxy_close').onclick = function () {
      box.style.opacity = '0';
      box.style.transform = 'translateY(20px)';
      setTimeout(function () { box.remove(); }, 350);
    };
  }

  if (document.body) mount();
  else document.addEventListener('DOMContentLoaded', mount);
})();
