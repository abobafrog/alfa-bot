# Multi-arch базовый образ Playwright (есть и amd64, и arm64 — на Apple Silicon
# собирается НАТИВНО, без QEMU). Платформа НЕ фиксируется → берётся арх. хоста.
FROM mcr.microsoft.com/playwright/python:v1.47.0-jammy

# Live-view стек (только здесь, не в worker!): X-дисплей + VNC + noVNC
# DEBIAN_FRONTEND=noninteractive + TZ — иначе tzdata зависает на интерактивном
# вопросе про часовой пояс и сборка стоит вечно.
ENV DEBIAN_FRONTEND=noninteractive TZ=Etc/UTC
RUN apt-get update && apt-get install -y --no-install-recommends \
        xvfb x11vnc x11-utils novnc websockify \
    && rm -rf /var/lib/apt/lists/*

# Мобильный ввод: по тапу фокусируем скрытое поле noVNC → клавиатура телефона
# всплывает сама (без язычка-панели). Патчим оба возможных пути vnc.html.
RUN python3 - <<'PY'
import os, re
# Внедряем в <head> (до модулей noVNC), чтобы успеть подменить WebSocket:
#  1) хук WebSocket: после закрытия соединения (бот забрал сессию после входа)
#     показываем чистый экран «Готово» и пробуем закрыть окно — пользователь не
#     видит noVNC и не делает лишних движений;
#  2) прячем ползунок noVNC;
#  3) по тапу фокусируем поле ввода → клавиатура телефона.
inject = r'''<style>#noVNC_control_bar_anchor{display:none!important}
html,body,canvas,[id*=noVNC]{touch-action:pinch-zoom!important}</style>
<script>
(function(){
  var O=window.WebSocket; if(!O||O.__patched)return;
  var everOpen=false;
  function done(){
    try{
      var d=document.createElement('div');
      d.style.cssText='position:fixed;inset:0;z-index:2147483647;display:flex;flex-direction:column;align-items:center;justify-content:center;background:#fff;color:#111;text-align:center;padding:24px;font:600 22px -apple-system,system-ui,Roboto,sans-serif';
      d.innerHTML='✅ Вход выполнен<br><span style="font-weight:400;font-size:16px;color:#666;margin-top:12px;display:block">Можно закрыть это окно и вернуться в Telegram</span>';
      document.documentElement.appendChild(d);
    }catch(e){}
    setTimeout(function(){try{window.close();}catch(e){}},700);
  }
  function H(){ var ws=new O(arguments[0],arguments[1]);
    ws.addEventListener('open',function(){everOpen=true;});
    ws.addEventListener('close',function(){if(everOpen)done();});
    return ws; }
  H.prototype=O.prototype; H.CONNECTING=0;H.OPEN=1;H.CLOSING=2;H.CLOSED=3;
  H.__patched=true; window.WebSocket=H;
})();
window.addEventListener("load",function(){document.addEventListener("touchend",function(){var k=document.getElementById("noVNC_keyboardinput");if(k){try{k.focus()}catch(e){}}},true)});
</script>'''
for p in ("/usr/share/novnc/vnc.html", "/usr/share/novnc/vnc_lite.html"):
    if os.path.exists(p):
        s = open(p, encoding="utf-8").read()
        if "everOpen" in s:
            continue
        # разрешить пинч-зум (приближать/отдалять)
        s = re.sub(r"user-scalable=no", "user-scalable=yes", s)
        s = re.sub(r"maximum-scale=[0-9.]+", "maximum-scale=5.0", s)
        m = re.search(r"<head[^>]*>", s)
        if m:
            s = s[:m.end()] + inject + s[m.end():]
            open(p, "w", encoding="utf-8").write(s)
            print("patched", p)
PY

WORKDIR /app
ENV PYTHONPATH=/app PYTHONUNBUFFERED=1

COPY services/gateway/requirements.txt /tmp/req.txt
RUN pip install --no-cache-dir -r /tmp/req.txt

COPY . /app

EXPOSE 8000
CMD ["uvicorn", "services.gateway.main:app", "--host", "0.0.0.0", "--port", "8000"]
