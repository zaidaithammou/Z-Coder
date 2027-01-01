"""Web UI for Z Coder, aiohttp server (already in the venv).

Serves a single-page chat interface plus a JSON/SSE API on top of the same
Agent used by the CLI. Command approvals that would block on input() in the
CLI are queued here and resolved through /api/decision buttons in the UI.

Run:  python -m agent.webui [--port 8091] [--workspace DIR]
"""

import argparse
import asyncio
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

from aiohttp import web

from . import config as cfgmod
from . import session as session_mod
from . import stt
from .agent import Agent

MODEL_NAME = "Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf"
MODEL_URL = (
    "https://huggingface.co/bartowski/"
    "Qwen2.5-Coder-7B-Instruct-GGUF/resolve/main/" + MODEL_NAME
)

INDEX_HTML = r"""<!doctype html>
<html><head><meta charset="utf-8"><title>Z Coder</title>
<style>
:root{--bg:#0b0e14;--panel:#12161f;--panel2:#171d29;--border:#242c3b;--fg:#e8eaf0;--dim:#7d8698;--acc:#5b8cff;--acc2:#7c5bff;--ok:#3fb96f;--warn:#e0a93e;--err:#e05e5e}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.5 "Segoe UI",system-ui,sans-serif;height:100vh;display:flex;flex-direction:column}
button{font-family:inherit}
::-webkit-scrollbar{width:8px;height:8px}::-webkit-scrollbar-thumb{background:#2a3140;border-radius:8px}::-webkit-scrollbar-track{background:transparent}
::selection{background:#5b8cff55}
header{display:flex;gap:10px;align-items:center;padding:10px 18px;background:var(--panel);border-bottom:1px solid var(--border)}
.brand{font-size:15px;font-weight:700;letter-spacing:.3px;display:flex;flex-direction:column;align-items:flex-start;gap:2px;white-space:nowrap;cursor:pointer;line-height:1.25}
.brand-row{display:flex;align-items:center;gap:8px}
.brand-sub{font-size:10.5px;font-weight:400;color:var(--dim);letter-spacing:.2px}
.ctx{position:relative;display:inline-flex;cursor:pointer}
.ctx svg{width:36px;height:36px;display:block}
.ctx-tip{position:absolute;bottom:calc(100% + 6px);left:50%;transform:translateX(-50%);background:var(--panel2);border:1px solid var(--border);border-radius:8px;padding:4px 10px;font-size:11px;color:var(--fg);white-space:nowrap;opacity:0;pointer-events:none;transition:opacity .15s;z-index:20}
.ctx:hover .ctx-tip,.ctx.open .ctx-tip{opacity:1}
.mode-wrap{display:flex;align-items:center;gap:7px;flex:none}
#m-mode{font-size:11px;color:var(--dim);white-space:nowrap;font-family:Consolas,monospace}
.sep{flex:none;width:1px;height:26px;background:var(--border);margin:0 2px}
.skill-list{max-height:190px;overflow-y:auto;display:flex;flex-direction:column;margin:0 -4px}
.skill-list label{display:flex;gap:7px;align-items:baseline;font-size:12px;color:var(--fg);padding:3px 6px;border-radius:6px;cursor:pointer}
.skill-list label:hover{background:var(--panel2)}
.skill-list input{accent-color:var(--acc);flex:none;position:relative;top:1px}
.bz{display:inline-block;height:1.15em;overflow:hidden;vertical-align:-0.18em;padding:0 .06em}
.bz-in{display:flex;flex-direction:column;transition:transform .35s cubic-bezier(.2,.8,.2,1)}
.bz-in span{height:1.15em;display:flex;align-items:center;justify-content:center;line-height:1}
.bz .z-lat{color:var(--acc)}
.bz .z-ber{color:#B0E4CC;font-family:Ebrima,"Segoe UI",system-ui,sans-serif}
.brand{cursor:pointer}
.brand:hover .bz-in{transform:translateY(-50%)}
.pill{padding:3px 10px;border-radius:99px;background:var(--panel2);border:1px solid var(--border);color:var(--dim);font-size:11px;font-family:Consolas,monospace;white-space:nowrap}
.pill b{color:var(--fg);font-weight:600}
.spacer{flex:1}
select,button{background:var(--panel2);color:var(--fg);border:1px solid var(--border);border-radius:8px;padding:6px 12px;font-size:12.5px;cursor:pointer;transition:border-color .15s,background .15s}
button:hover{border-color:var(--acc)}
button:focus-visible,select:focus-visible,input:focus-visible{outline:2px solid var(--acc);outline-offset:1px}
button.primary{background:linear-gradient(135deg,var(--acc),var(--acc2));border:none;color:#fff;font-weight:600}
button.primary:hover{filter:brightness(1.1)}
button.primary:disabled{opacity:.5;cursor:default}
#wsbar{display:flex;align-items:center;gap:10px;padding:8px 18px;background:var(--panel2);border-bottom:1px solid var(--border);font-size:12px;min-width:0;flex-wrap:wrap;row-gap:6px}
#wsbar svg{width:15px;height:15px;color:var(--acc);flex:none}
#wsChips{display:flex;gap:6px;flex-wrap:wrap;flex:1;min-width:0}
.ws-chip{display:inline-flex;align-items:center;gap:2px;background:var(--panel);border:1px solid var(--border);border-radius:99px;padding:2px 4px 2px 10px;font-size:11.5px;max-width:230px}
.ws-chip .wn{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ws-chip .wx{background:none;border:none;color:var(--dim);cursor:pointer;font-size:13px;padding:0 5px;border-radius:50%;line-height:1.3}
.ws-chip .wx:hover{color:var(--err);background:var(--panel2)}
#wsbar>button{flex:none;padding:4px 12px;font-size:12px}
#main{flex:1;display:flex;min-height:0}
#side{width:250px;flex:none;border-right:1px solid var(--border);padding:12px 10px;overflow:hidden;font-size:12px;color:var(--dim);display:flex;flex-direction:column;background:var(--panel)}
#side h4{margin:12px 2px 6px;color:var(--fg);font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:.8px}
#s-chats{flex:1;overflow-y:auto;min-height:40px}
#s-chats .chat-item{display:flex;align-items:center;gap:2px;padding:7px 9px;border-radius:8px;cursor:pointer;color:var(--fg);margin-bottom:2px;border:1px solid transparent}
#s-chats .chat-main{flex:1;min-width:0}
#s-chats .del{flex:none;opacity:0;background:none;border:none;color:var(--dim);padding:3px 5px;border-radius:6px;cursor:pointer;display:flex;align-items:center}
#s-chats .chat-item:hover .del,#s-chats .del:focus-visible{opacity:1}
#s-chats .del:hover{color:var(--err);background:var(--panel2)}
#s-chats .chat-item:hover{background:var(--panel2)}
#s-chats .chat-item.active{background:#1d2740;border-color:#2c3f6b}
#s-chats .t{font-size:12.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#s-chats .d{font-size:10.5px;color:var(--dim);margin-top:1px}
#sideFoot{margin-top:auto;display:flex;align-items:center;justify-content:center;gap:14px}
.srv{display:inline-flex;align-items:center;gap:6px;font-size:11px;color:var(--dim);white-space:nowrap}
.srv i{width:8px;height:8px;border-radius:50%;background:var(--dim);flex:none}
.srv.ok i{background:var(--ok)}
.srv.down i{background:var(--err)}
#metricsBtn{padding:5px 14px;font-size:12px;color:var(--dim);cursor:pointer;border:1px solid var(--border);border-radius:8px;background:var(--panel2)}
#metricsBtn:hover{color:var(--fg);border-color:var(--acc)}
#metricsPanel{position:fixed;left:262px;bottom:16px;width:340px;max-height:62vh;overflow:auto;background:var(--panel);border:1px solid var(--border);border-radius:12px;padding:14px 16px;z-index:10;box-shadow:0 12px 32px #000a}
#metricsPanel h4{margin:12px 0 4px;color:var(--dim);font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:.8px}
#metricsPanel h4:first-child{margin-top:0}
#settingsPanel{position:fixed;top:92px;right:16px;width:290px;background:var(--panel);border:1px solid var(--border);border-radius:12px;padding:14px 16px;z-index:11;box-shadow:0 12px 32px #000a}
#settingsPanel h4{margin:0 0 8px;color:var(--dim);font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:.8px}
.set-row label{display:block;font-size:12.5px;color:var(--fg);margin-bottom:6px}
.set-row select{width:100%}
.hint{font-size:11px;color:var(--dim);margin-top:8px;line-height:1.45}
#chat{flex:1;display:flex;flex-direction:column;min-width:0}
#log{flex:1;overflow-y:auto;padding:22px 26px;display:flex;flex-direction:column;gap:12px}
#log:empty::before{content:"Ask Z Coder anything. Type below or tap the mic.";margin:auto;color:var(--dim);font-size:15px;text-align:center;opacity:.6}
.msg{max-width:78%;padding:11px 15px;border-radius:14px;white-space:pre-wrap;word-break:break-word;font-size:14px;line-height:1.55}
.user{align-self:flex-end;background:#1a2540;border:1px solid #2b3f6b;border-bottom-right-radius:4px}
.agent{align-self:flex-start;background:var(--panel2);border:1px solid var(--border);border-bottom-left-radius:4px}
.tool{align-self:flex-start;background:#10141d;border:1px solid var(--border);border-left:3px solid var(--acc);font-family:Consolas,monospace;font-size:11.5px;max-width:80%;padding:8px 12px;border-radius:8px;white-space:pre-wrap;word-break:break-all;color:var(--dim)}
.tool .tname{color:var(--acc);font-weight:600}
.approval{align-self:stretch;max-width:640px;background:#241d0e;border:1px solid #5c4a1e;border-radius:10px;padding:11px 15px}
.approval code{color:var(--warn);font-family:Consolas,monospace;font-size:12px}
.approval button{margin-right:6px}
.caveat{color:var(--warn);font-size:12px}
#compose{padding:10px 18px 14px}
#composeBox{display:flex;gap:8px;align-items:center;background:var(--panel2);border:1px solid var(--border);border-radius:14px;padding:8px 8px 8px 14px;transition:border-color .15s}
#composeBox:focus-within{border-color:var(--acc)}
#composeBox select{padding:5px 8px;font-size:12px}
#input{flex:1;background:transparent;border:none;color:var(--fg);padding:8px 0;font-size:14px;resize:none;height:44px;font-family:inherit;line-height:1.5}
#input:focus{outline:none}
#input::placeholder{color:var(--dim)}
#micBtn{flex:none;width:38px;height:38px;padding:0;display:flex;align-items:center;justify-content:center;border-radius:10px}
#micBtn svg{width:17px;height:17px}
#micBtn.recording{background:var(--err);border-color:var(--err);color:#fff;animation:pulse 1s infinite}
@keyframes pulse{50%{opacity:.55}}
#sendBtn{flex:none;height:38px;padding:0 18px;border-radius:10px}
#status{font-size:12px;color:var(--dim);padding:2px 18px 8px;min-height:18px}
.spin{display:inline-block;width:12px;height:12px;border:2px solid var(--dim);border-top-color:var(--acc);border-radius:50%;animation:sp 1s linear infinite;vertical-align:-2px}
@keyframes sp{to{transform:rotate(360deg)}}
</style></head><body>
<header>
<span class="brand"><span class="brand-row"><span class="bz" title="Z"><span class="bz-in"><span class="z-lat">Z</span><span class="z-ber">ⵣ</span></span></span> Coder</span><span class="brand-sub">based on <b id="m-model">…</b></span></span>
<span class="spacer"></span>
<button onclick="newChat()">New chat</button>
<button onclick="toggleSettings()" title="Settings">Settings</button>
</header>
<div id="wsbar">
<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>
<span id="wsChips"></span>
<button onclick="pickWorkspace()" title="Add workspace folders">+ Folder</button>
</div>
<div id="settingsPanel" style="display:none">
<h4>Settings</h4>
<div class="set-row"><label for="autoSaveSel">Auto-save conversations</label>
<select id="autoSaveSel">
<option value="0">Off</option>
<option value="15">Every 15 min</option>
<option value="30">Every 30 min</option>
<option value="60">Every 1 hr</option>
</select></div>
<div class="hint">The active chat is saved automatically and shows up under Recent conversations. Switching chats or workspace also saves pending messages.</div>
<h4>Skills</h4>
<div id="skillList" class="skill-list"></div>
<h4>Model</h4>
<div class="set-row"><div id="modelStatus" class="hint" style="margin-top:0">…</div>
<div id="modelBarWrap" style="display:none;margin-top:8px"><div style="height:6px;background:var(--panel2);border-radius:99px;overflow:hidden"><div id="modelBarIn" style="height:100%;width:0;background:linear-gradient(90deg,var(--acc),var(--acc2));transition:width .3s"></div></div>
<div id="modelPct" class="hint"></div></div>
<button id="modelBtn" onclick="downloadModel()" style="margin-top:8px">Download model</button></div>
<div class="hint">Qwen2.5-Coder-7B Q4_K_M (~4.7 GB) from Hugging Face, saved to models/coding/. Required once; the app then starts the model server automatically.</div>
</div>
<div id="main">
<div id="side"><h4>Recent conversations</h4><div id="s-chats"></div>
<div id="sideFoot"><span class="srv ok" id="m-health"><i></i><span>server …</span></span><span class="ctx" id="ctxBox"><svg viewBox="0 0 36 36" aria-hidden="true"><circle cx="18" cy="18" r="15.5" fill="none" stroke="#242c3b" stroke-width="3.5"/><circle id="ctxArc" cx="18" cy="18" r="15.5" fill="none" stroke="#5b8cff" stroke-width="3.5" stroke-linecap="round" stroke-dasharray="97.4" stroke-dashoffset="97.4" transform="rotate(-90 18 18)"/><text id="ctxPct" x="18" y="18" text-anchor="middle" dominant-baseline="central" font-size="9" fill="#e8eaf0">0%</text></svg><span class="ctx-tip" id="ctxTip"></span></span><div id="metricsBtn" onclick="toggleMetrics()">Metrics</div></div>
<div id="metricsPanel" style="display:none">
<h4>Workspace</h4><div id="s-ws">…</div><h4>Evidence</h4><div id="s-ev">…</div><h4>Last verification</h4><div id="s-ver">…</div><h4>Skills matched</h4><div id="s-sk">…</div>
</div></div>
<div id="chat"><div id="log"></div><div id="status"></div>
<div id="compose"><div id="composeBox"><span class="mode-wrap"><select id="modeSel" title="Command execution mode"><option value="restricted">restricted</option><option value="trusted">trusted</option></select><span id="m-mode"></span></span><span class="sep"></span><textarea id="input" placeholder="Ask Z Coder… (Enter to send, Shift+Enter for newline)"></textarea><button id="micBtn" onclick="toggleMic()" title="Voice input"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 10a7 7 0 0 0 14 0M12 19v3"/></svg></button><button class="primary" id="sendBtn" onclick="send()">Send</button></div></div>
</div></div>
<script>
const log=document.getElementById('log'),input=document.getElementById('input'),statusEl=document.getElementById('status');
let busy=false;
function el(cls,html){const d=document.createElement('div');d.className=cls;d.innerHTML=html;log.appendChild(d);log.scrollTop=log.scrollHeight;return d}
function fmtArgs(a){try{return JSON.stringify(a).slice(0,300)}catch(e){return String(a).slice(0,300)}}
async function api(p,opt){const r=await fetch(p,opt);return r.json()}
let wsPaths=[];
function renderWs(){
 const box=document.getElementById('wsChips');box.innerHTML='';
 wsPaths.forEach(p=>{const c=document.createElement('span');c.className='ws-chip';
  const n=document.createElement('span');n.className='wn';n.textContent=p.split(/[\\/]/).filter(Boolean).pop()||p;n.title=p;
  const x=document.createElement('button');x.className='wx';x.type='button';x.title='Remove folder';x.textContent='×';
  x.onclick=()=>removeWorkspace(p);
  c.appendChild(n);c.appendChild(x);box.appendChild(c)});
}
async function refresh(){
 try{const s=await api('/api/status');
  document.getElementById('m-model').textContent=s.model;
  document.getElementById('m-mode').textContent=s.mode+' (auto:'+s.auto+')';
  setCtx(s.ctx_used,s.ctx_tokens);
  const h=document.getElementById('m-health');
  h.className='srv '+(s.server_ok?'ok':'down');
  h.querySelector('span').textContent=s.server_ok?'server online':'server offline';
  document.getElementById('s-ws').textContent=(s.workspaces||[s.workspace]).join(' + ');
  wsPaths=s.workspaces||[s.workspace];renderWs();
  document.getElementById('s-ev').textContent=s.evidence+' records · '+s.commands+' cmds ('+s.denied+' denied)';
  document.getElementById('modeSel').value=s.mode;
  const v=s.last_verification;
  document.getElementById('s-ver').innerHTML=v&&v.claims.length?v.claims.map(c=>`<div>${c.verified?'✅':'⚠️'} ${c.claim}</div>`).join(''):'(none)';
  document.getElementById('s-sk').textContent=(s.last_matched&&s.last_matched.length?s.last_matched.join(', '):'-');
 }catch(e){}
}
function toggleMetrics(){const p=document.getElementById('metricsPanel');p.style.display=p.style.display==='none'?'block':'none'}
function setCtx(used,total){
 const pct=total?Math.min(100,Math.round(used/total*100)):0,C=97.4;
 const arc=document.getElementById('ctxArc');
 arc.setAttribute('stroke-dashoffset',C*(1-pct/100));
 arc.setAttribute('stroke',pct>85?'#e05e5e':pct>60?'#e0a93e':'#5b8cff');
 document.getElementById('ctxPct').textContent=pct+'%';
 const t='ctx '+used.toLocaleString()+' / '+total.toLocaleString()+' tokens';
 document.getElementById('ctxTip').textContent=t;
 document.getElementById('ctxBox').title=t;
}
document.getElementById('ctxBox').onclick=()=>document.getElementById('ctxBox').classList.toggle('open');
async function loadSkills(){try{const r=await api('/api/skills');const box=document.getElementById('skillList');box.innerHTML='';(r.skills||[]).forEach(s=>{const l=document.createElement('label');const c=document.createElement('input');c.type='checkbox';c.checked=s.enabled;c.dataset.sk=s.name;const n=document.createElement('span');n.textContent=s.name;n.title=s.description||'';l.appendChild(c);l.appendChild(n);box.appendChild(l)})}catch(e){}}
document.getElementById('skillList').addEventListener('change',async()=>{const dis=[...document.querySelectorAll('#skillList input:not(:checked)')].map(i=>i.dataset.sk);await api('/api/skills',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({disabled:dis})})});
async function pickWorkspace(){
 statusEl.textContent='pick folders…';
 const r=await api('/api/pick_workspace',{method:'POST'});
 statusEl.textContent='';
 const add=r.paths||(r.path?[r.path]:[]);
 if(!add.length)return;
 await setWorkspaces([...new Set([...wsPaths,...add])]);
}
async function removeWorkspace(p){await setWorkspaces(wsPaths.filter(x=>x!==p))}
async function setWorkspaces(paths){
 if(!paths||!paths.length)return;
 const r=await api('/api/workspace',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({paths})});
 if(r.error){statusEl.textContent='workspace: '+r.error}
 else{wsPaths=r.workspaces||paths;renderWs();statusEl.textContent='workspaces: '+wsPaths.length+' folder(s)';log.innerHTML='';loadSessions();refresh()}
}
async function newChat(){await api('/api/new',{method:'POST'});log.innerHTML='';statusEl.textContent='';document.querySelectorAll('.chat-item').forEach(x=>x.classList.remove('active'));loadSessions();refresh()}
async function loadSessions(){
 try{const r=await api('/api/sessions');const box=document.getElementById('s-chats');box.innerHTML='';
  (r.sessions||[]).forEach(s=>{const d=document.createElement('div');d.className='chat-item'+(s.file===r.active?' active':'');
   const m=document.createElement('div');m.className='chat-main';
   m.innerHTML='<div class="t"></div><div class="d"></div>';
   m.querySelector('.t').textContent=s.title||s.file;
   m.querySelector('.d').textContent=(s.saved_at||'').slice(0,16).replace('T',' ')+' · '+(s.n||0)+' msgs';
   m.title=s.file;m.onclick=()=>resumeChat(s.file);
   const b=document.createElement('button');b.className='del';b.type='button';b.title='Delete conversation';
   b.innerHTML='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" width="13" height="13"><path d="M4 7h16M9 7V4h6v3M6.5 7l1 13h9l1-13M10 11v6M14 11v6"/></svg>';
   b.onclick=async e=>{e.stopPropagation();
    if(!confirm('Delete "'+(s.title||s.file)+'"?\n\nThis conversation\'s context cannot be recovered. Only delete chats you no longer need.'))return;
    await api('/api/delete_session',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:s.file})});
    if(r.active===s.file){log.innerHTML='';document.querySelectorAll('.chat-item').forEach(x=>x.classList.remove('active'))}
    loadSessions();refresh()};
   d.appendChild(m);d.appendChild(b);box.appendChild(d)});
 }catch(e){}
}
async function resumeChat(name){
 if(busy){statusEl.textContent='wait for the current reply first';return}
 const r=await api('/api/resume',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name})});
 if(r.error){statusEl.textContent=r.error;return}
 log.innerHTML='';(r.history||[]).forEach(h=>{el(h.role==='user'?'msg user':'msg agent',(h.text||'').replace(/</g,'&lt;'))});
 log.scrollTop=log.scrollHeight;statusEl.textContent='';loadSessions();refresh();
}
async function toggleSettings(){const p=document.getElementById('settingsPanel');const show=p.style.display==='none';p.style.display=show?'block':'none';if(show)loadSettings()}
async function loadSettings(){try{const s=await api('/api/settings');document.getElementById('autoSaveSel').value=String(s.autosave_minutes)}catch(e){}loadSkills();loadModel()}
function gb(n){return (n/1073741824).toFixed(2)+' GB'}
async function loadModel(){try{const m=await api('/api/model_status');const st=document.getElementById('modelStatus'),btn=document.getElementById('modelBtn'),wrap=document.getElementById('modelBarWrap');
 if(m.present){st.textContent='ready · '+gb(m.size);btn.style.display='none';wrap.style.display='none'}
 else if(m.downloading){const pct=m.total?Math.round(m.done/m.total*100):0;st.textContent='downloading '+(m.name||'model')+'…';btn.disabled=true;btn.textContent='Downloading…';wrap.style.display='block';document.getElementById('modelBarIn').style.width=pct+'%';document.getElementById('modelPct').textContent=(pct?pct+'% · ':'')+gb(m.done)+(m.total?' / '+gb(m.total):'');setTimeout(loadModel,1500)}
 else{st.textContent=m.error?'download failed: '+m.error:'not installed';btn.disabled=false;btn.textContent='Download model';wrap.style.display='none'}
}catch(e){}}
async function downloadModel(){const r=await api('/api/model_download',{method:'POST'});if(r.error)document.getElementById('modelStatus').textContent=r.error;loadModel()}
document.getElementById('autoSaveSel').onchange=async e=>{await api('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({autosave_minutes:parseInt(e.target.value,10)})})};
document.getElementById('modeSel').onchange=async e=>{await api('/api/mode',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({mode:e.target.value})});refresh()};
input.addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();send()}});
function send(){
 const msg=input.value.trim();if(!msg||busy)return;
 input.value='';busy=true;document.getElementById('sendBtn').disabled=true;
 el('msg user',msg.replace(/</g,'&lt;'));
 const work=el('msg agent','<span class="spin"></span> working…');
 const finalDiv=el('msg agent','');finalDiv.style.display='none';
 statusEl.innerHTML='<span class="spin"></span> agent working, tool calls appear below';
 const es=new EventSource('/api/chat?message='+encodeURIComponent(msg));
 let live='';
 es.onmessage=ev=>{
  const d=JSON.parse(ev.data);
  if(d.type==='tool_call'){el('tool','⚙ <span class="tname">'+d.name+'</span> '+fmtArgs(d.arguments)+(d.duplicate?' <i>(cached)</i>':''))}
  else if(d.type==='tool_result'){/* results shown inline via next tool_call; keep quiet */}
  else if(d.type==='assistant'){live=d.text;work.innerHTML=live.replace(/</g,'&lt;')}
  else if(d.type==='approval_request'){
   const box=el('approval','<div>⚠ <b>'+d.risk+'</b> command needs approval</div><code>'+d.command.replace(/</g,'&lt;')+'</code><div style="margin-top:6px"><button class="primary" onclick="decide(\''+d.id+'\',true)">Allow</button> <button onclick="decide(\''+d.id+'\',false)">Deny</button></div>');
   box.id='ap-'+d.id;
  }
  else if(d.type==='verification'){statusEl.textContent='verification: '+(d.unverified&&d.unverified.length?('UNVERIFIED '+d.unverified.join(',')):'claims verified')}
  else if(d.type==='done'){es.close();busy=false;document.getElementById('sendBtn').disabled=false;work.remove();finalDiv.style.display='';finalDiv.innerHTML=(d.reply||live).replace(/</g,'&lt;');statusEl.textContent='';loadSessions();refresh()}
  else if(d.type==='error'){es.close();busy=false;document.getElementById('sendBtn').disabled=false;work.innerHTML='error: '+d.message;statusEl.textContent='';refresh()}
 };
 es.onerror=()=>{if(!busy)return;es.close();busy=false;document.getElementById('sendBtn').disabled=false;statusEl.textContent='connection lost'};
}
let rec=null,chunks=[],micOn=false;
async function toggleMic(){
 if(micOn){if(rec&&rec.state!=='inactive')rec.stop();return}
 try{
  const s=await navigator.mediaDevices.getUserMedia({audio:true});
  rec=new MediaRecorder(s);chunks=[];
  rec.ondataavailable=e=>{if(e.data.size)chunks.push(e.data)};
  rec.onstop=async()=>{
   s.getTracks().forEach(t=>t.stop());micOn=false;
   document.getElementById('micBtn').classList.remove('recording');
   statusEl.textContent='transcribing…';
   const blob=new Blob(chunks,{type:rec.mimeType||'audio/webm'});
   try{
    const r=await fetch('/api/transcribe',{method:'POST',headers:{'Content-Type':blob.type},body:blob});
    const d=await r.json();
    statusEl.textContent='';
    if(d.text){input.value=(input.value?input.value.replace(/\s+$/,'')+' ':'')+d.text;input.focus()}
    else statusEl.textContent=d.error||'no speech detected';
   }catch(e){statusEl.textContent='transcription failed'}
  };
  rec.start();micOn=true;
  document.getElementById('micBtn').classList.add('recording');
  statusEl.textContent='listening… click mic again to stop';
 }catch(e){statusEl.textContent='mic blocked: '+e.message+'. Allow microphone access for this site (lock icon in address bar), or try Chrome/Edge.'}
}
async function decide(id,allow){await api('/api/decision',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id,allow})});const b=document.getElementById('ap-'+id);if(b)b.innerHTML='<i>'+(allow?'allowed':'denied')+'</i>'}
setInterval(refresh,8000);refresh();loadSessions();
</script></body></html>"""



class WebUI:
    def __init__(self, cfg):
        self.cfg = cfg
        settings = self._load_settings()
        ws = settings.get("workspaces")
        if isinstance(ws, list) and ws:
            cfg["workspaces"] = [str(p) for p in ws]
            cfg["workspace"] = ws[0]
        self.agent = Agent(cfg, on_event=lambda k, d: None)
        self._chat_lock = asyncio.Lock()
        self._pending = {}  # approval id -> dict
        self._pending_lock = threading.Lock()
        self._pending_seq = 0
        self._chat_name = None  # active chat's session filename
        self._last_save = 0.0
        self.autosave_minutes = int(settings.get("autosave_minutes", 15))
        self.disabled_skills = set(settings.get("disabled_skills", []))
        self._apply_skill_filter()
        self.agent._tool_ctx.approver = self._make_approver()
        self._dl_lock = threading.Lock()
        self._dl = {"state": "idle", "done": 0, "total": 0, "error": ""}

    def _apply_skill_filter(self):
        agent = self.agent
        all_names = set(getattr(agent, "_all_skills", agent.skills))
        agent.set_skills_enabled(all_names - self.disabled_skills)

    def _settings_path(self):
        return os.path.join(cfgmod.PKG_DIR, "webui-settings.json")

    def _load_settings(self):
        try:
            with open(self._settings_path(), encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def _store_settings(self, data):
        try:
            with open(self._settings_path(), "w", encoding="utf-8") as f:
                json.dump(data, f)
        except OSError:
            pass

    def _make_approver(self):
        def approve(risk, reasons, cmd):
            loop = getattr(self, "_loop", None)
            with self._pending_lock:
                self._pending_seq += 1
                aid = f"ap{self._pending_seq}"
                item = {
                    "id": aid,
                    "risk": risk,
                    "reasons": reasons,
                    "command": cmd[:500],
                    "event": threading.Event(),
                    "result": {"allow": False},
                }
                self._pending[aid] = item
            if loop is not None:
                loop.call_soon_threadsafe(self._emit_approval, item)
            item["event"].wait(timeout=600)
            with self._pending_lock:
                self._pending.pop(aid, None)
            return item["result"]["allow"]

        return approve

    def bind_loop(self, loop):
        self._loop = loop

    # called on the event loop via call_soon_threadsafe
    def _emit_approval(self, item):
        q = getattr(self, "_active_queue", None)
        if q is not None:
            try:
                q.put_nowait(
                    {
                        "type": "approval_request",
                        "id": item["id"],
                        "risk": item["risk"],
                        "command": item["command"],
                    }
                )
            except Exception:
                pass

    # ---- handlers ----
    async def index(self, request):
        return web.Response(text=INDEX_HTML, content_type="text/html")

    async def status(self, request):
        a = self.agent
        est = a._est_tokens(a.messages) if a.messages else 0
        ok = False

        def _health():
            try:
                urllib.request.urlopen(
                    self.cfg["base_url"].rsplit("/v1", 1)[0] + "/health",
                    timeout=3,
                )
                return True
            except Exception:
                return False

        ok = await asyncio.to_thread(_health)
        return web.json_response(
            {
                "model": self.cfg["model"],
                "base_url": self.cfg["base_url"],
                "mode": a.command_mode,
                "auto": a._tool_ctx.auto_approve,
                "skills": len(a.skills),
                "ctx_tokens": self.cfg["context_tokens"],
                "ctx_used": est,
                "workspace": a.root,
                "workspaces": a.roots,
                "evidence": len(a.evidence),
                "commands": len(a.command_log),
                "denied": sum(
                    1 for r in a.command_log if r.get("decision") == "denied"
                ),
                "server_ok": ok,
                "last_verification": a.last_verification,
                "last_matched": a.last_matched_skills,
            }
        )

    async def history(self, request):
        return web.json_response(
            {
                "evidence": [
                    {k: v for k, v in r.items() if k != "output"}
                    | {"output": str(r.get("output", ""))[:500]}
                    for r in self.agent.evidence[-30:]
                ],
                "commands": self.agent.command_log[-30:],
            }
        )

    async def set_mode(self, request):
        data = await request.json()
        mode = str(data.get("mode", "")).lower()
        if mode not in ("restricted", "trusted"):
            return web.json_response({"error": "bad mode"}, status=400)
        a = self.agent
        a.command_mode = mode
        a._tool_ctx.command_mode = mode
        a._tool_ctx.auto_approve = "medium" if mode == "trusted" else "low"
        return web.json_response({"mode": mode})

    async def sessions(self, request):
        return web.json_response(
            {
                "active": self._chat_name,
                "sessions": [
                    {
                        "file": f,
                        "title": meta.get("title", ""),
                        "saved_at": meta.get("saved_at", ""),
                        "n": meta.get("n_messages", 0),
                    }
                    for f, meta in session_mod.list_sessions(self.agent.root)
                ],
            }
        )

    def _pick_folder(self):
        """Open the native Windows folder picker. Runs in a worker thread;
        returns the chosen path or None if cancelled/unavailable."""
        try:
            import tkinter as tk
            from tkinter import filedialog

            root = tk.Tk()
            root.withdraw()
            root.attributes("-topmost", True)
            try:
                return filedialog.askdirectory(
                    parent=root, title="Select workspace folder"
                ) or None
            finally:
                root.destroy()
        except Exception:
            pass
        try:
            ps = (
                "Add-Type -AssemblyName System.Windows.Forms; "
                "$d = New-Object System.Windows.Forms.FolderBrowserDialog; "
                "$d.Description = 'Select workspace folder'; "
                "if ($d.ShowDialog() -eq 'OK') { $d.SelectedPath }"
            )
            out = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps],
                check=False, capture_output=True, text=True, timeout=300,
            )
            path = out.stdout.strip()
            return path or None
        except Exception:
            return None

    def _pick_folders_ps(self):
        """Multi-select folder dialog via IFileOpenDialog (COM). Returns a
        list of paths, or None if unavailable/cancelled."""
        code = r"""
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;

[ComImport(), Guid("42f85136-db7e-439c-85f1-e4075d135fc8"),
 InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IFileOpenDialog
{
    [PreserveSig] int Show(IntPtr parent);
    void SetFileTypes(); void SetFileTypeIndex(); void GetFileTypeIndex();
    void Advise(); void Unadvise();
    void SetOptions(uint fos); void GetOptions(out uint fos);
    void SetDefaultFolder(IShellItem psi);
    void SetFolder(IShellItem psi);
    void GetFolder(out IShellItem ppsi);
    void GetCurrentSelection(out IShellItem ppsi);
    void SetFileName(string pszName);
    void GetFileName(out string pszName);
    void SetTitle(string pszTitle);
    void SetOkButtonLabel(string pszText);
    void SetFileNameLabel(string pszLabel);
    void GetResult(out IShellItem ppsi);
    void GetResults(out IShellItemArray ppenum);
    void AddPlace(IShellItem psi, int fdap);
    void SetDefaultExtension(string pszDefaultExtension);
    void Close(int hr);
    void SetClientGuid(ref Guid guid);
    void ClearClientData();
    void SetFilter(IntPtr pFilter);
}

[ComImport(), Guid("43826D1E-E718-42EE-BC55-A1E261C37BFE"),
 InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IShellItem
{
    void BindToHandler(); void GetParent();
    void GetDisplayName(uint sigdnName, out string ppszName);
    void GetAttributes(uint sfgaoMask, out uint psfgaoAttribs);
    void Compare(IShellItem psi, uint hint, out int piOrder);
}

[ComImport(), Guid("B63EA76D-1F85-456F-A19C-48159EFA858B"),
 InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IShellItemArray
{
    void BindToHandler(); void GetPropertyStore();
    void GetPropertyDescriptionList(); void GetAttributes();
    void GetCount(out uint pdwCount);
    void GetItemAt(uint dwIndex, out IShellItem ppsi);
}

[ComImport(), Guid("DC1C5A9C-E88A-4dde-A5A1-60F82A20AEF7")]
public class FileOpenDialog { }

public static class FolderPicker
{
    public static string[] PickFolders(string title)
    {
        var dlg = (IFileOpenDialog)new FileOpenDialog();
        uint opts;
        dlg.GetOptions(out opts);
        opts |= 0x20 | 0x200 | 0x40; // PICKFOLDERS | ALLOWMULTISELECT | FORCEFILESYSTEM
        dlg.SetOptions(opts);
        dlg.SetTitle(title);
        if (dlg.Show(IntPtr.Zero) != 0) return new string[0];
        IShellItemArray items;
        dlg.GetResults(out items);
        uint count;
        items.GetCount(out count);
        var list = new List<string>();
        for (uint i = 0; i < count; i++)
        {
            IShellItem item;
            items.GetItemAt(i, out item);
            string p;
            item.GetDisplayName(0x80058000, out p); // SIGDN_FILESYSPATH
            list.Add(p);
        }
        return list.ToArray();
    }
}
"""
        ps = (
            "Add-Type -TypeDefinition @'\n" + code + "\n'@; "
            "$p = [FolderPicker]::PickFolders('Select workspace folders'); "
            "$p | ForEach-Object { $_ }"
        )
        try:
            out = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps],
                check=False, capture_output=True, text=True, timeout=300,
            )
            paths = [
                ln.strip() for ln in out.stdout.splitlines()
                if ln.strip() and os.path.isdir(ln.strip())
            ]
            return paths or None
        except Exception:
            return None

    def _pick_folders(self):
        """Open the native folder picker. Tries the multi-select dialog
        first, falls back to single-select. Returns a list of paths."""
        paths = self._pick_folders_ps()
        if paths:
            return paths
        single = self._pick_folder()
        return [single] if single else []

    async def pick_workspace(self, request):
        paths = await asyncio.to_thread(self._pick_folders)
        if not paths:
            return web.json_response({"cancelled": True})
        return web.json_response({"paths": paths})

    async def set_workspace(self, request):
        data = await request.json()
        raw = data.get("paths")
        if raw is None:
            raw = [data.get("path", "")]
        seen = {}
        for p in raw or []:
            ap = os.path.abspath(str(p).strip().strip('"'))
            if ap and os.path.isdir(ap):
                seen.setdefault(os.path.normcase(ap), ap)
        paths = list(seen.values())
        if not paths:
            return web.json_response({"error": "no valid directories"}, status=400)
        if [os.path.normcase(p) for p in paths] == [
            os.path.normcase(r) for r in self.agent.roots
        ]:
            return web.json_response({"ok": True, "workspaces": paths})
        self._autosave(force=True)
        new_cfg = dict(self.cfg)
        new_cfg["workspaces"] = paths
        new_cfg["workspace"] = paths[0]

        def _rebuild():
            a = Agent(new_cfg, on_event=lambda k, d: None)
            a.command_mode = self.agent.command_mode
            a._tool_ctx.command_mode = self.agent.command_mode
            a._tool_ctx.auto_approve = self.agent._tool_ctx.auto_approve
            a._tool_ctx.approver = self._make_approver()
            all_names = set(getattr(a, "_all_skills", a.skills))
            a.set_skills_enabled(all_names - self.disabled_skills)
            return a

        self.agent = await asyncio.to_thread(_rebuild)
        self._chat_name = None
        self._last_save = 0.0
        s = self._load_settings()
        s["workspaces"] = paths
        self._store_settings(s)
        return web.json_response({"ok": True, "workspaces": paths})

    async def get_settings(self, request):
        return web.json_response({"autosave_minutes": self.autosave_minutes})

    async def set_settings(self, request):
        data = await request.json()
        try:
            mins = int(data.get("autosave_minutes", 0))
        except (TypeError, ValueError):
            mins = -1
        if mins not in (0, 15, 30, 60):
            return web.json_response({"error": "bad interval"}, status=400)
        self.autosave_minutes = mins
        s = self._load_settings()
        s["autosave_minutes"] = mins
        self._store_settings(s)
        return web.json_response({"ok": True, "autosave_minutes": mins})

    async def list_skills(self, request):
        return web.json_response(
            {
                "skills": [
                    {
                        "name": n,
                        "description": s.description.split("\n")[0][:140],
                        "enabled": n not in self.disabled_skills,
                    }
                    for n, s in sorted(
                        getattr(self.agent, "_all_skills", self.agent.skills).items()
                    )
                ]
            }
        )

    async def set_skills(self, request):
        data = await request.json()
        disabled = data.get("disabled")
        if not isinstance(disabled, list):
            return web.json_response({"error": "bad payload"}, status=400)
        valid = set(getattr(self.agent, "_all_skills", self.agent.skills))
        self.disabled_skills = {str(x) for x in disabled if str(x) in valid}
        s = self._load_settings()
        s["disabled_skills"] = sorted(self.disabled_skills)
        self._store_settings(s)
        self._apply_skill_filter()
        return web.json_response(
            {"ok": True, "disabled": sorted(self.disabled_skills)}
        )

    def _model_path(self):
        return os.path.join(
            cfgmod.ROOT, "models", "coding", MODEL_NAME
        )

    async def model_status(self, request):
        path = self._model_path()
        present = os.path.isfile(path)
        size = os.path.getsize(path) if present else 0
        with self._dl_lock:
            dl = dict(self._dl)
        return web.json_response(
            {
                "name": MODEL_NAME,
                "present": present,
                "size": size,
                "downloading": dl["state"] == "downloading",
                "done": dl["done"],
                "total": dl["total"],
                "error": dl["error"],
            }
        )

    async def model_download(self, request):
        if os.path.isfile(self._model_path()):
            return web.json_response({"ok": True, "present": True})
        with self._dl_lock:
            if self._dl["state"] == "downloading":
                return web.json_response({"ok": True, "downloading": True})
            self._dl = {
                "state": "downloading", "done": 0, "total": 0, "error": ""
            }
        threading.Thread(
            target=self._download_model, daemon=True
        ).start()
        return web.json_response({"ok": True, "downloading": True})

    def _download_model(self):
        path = self._model_path()
        part = path + ".part"
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            req = urllib.request.Request(
                MODEL_URL, headers={"User-Agent": "zcoder/1.0"}
            )
            with urllib.request.urlopen(req, timeout=60) as resp, open(
                part, "wb"
            ) as f:
                total = int(resp.headers.get("Content-Length") or 0)
                with self._dl_lock:
                    self._dl["total"] = total
                done = 0
                while True:
                    chunk = resp.read(1 << 20)
                    if not chunk:
                        break
                    f.write(chunk)
                    done += len(chunk)
                    with self._dl_lock:
                        self._dl["done"] = done
            os.replace(part, path)
            with self._dl_lock:
                self._dl["state"] = "done"
            print("model download complete:", path)
            # server may have been missing the model at startup; retry now
            threading.Thread(
                target=_ensure_server,
                args=(cfgmod.ROOT, self.cfg),
                daemon=True,
            ).start()
        except Exception as e:
            try:
                os.remove(part)
            except OSError:
                pass
            with self._dl_lock:
                self._dl = {
                    "state": "error",
                    "done": 0,
                    "total": 0,
                    "error": str(e)[:300],
                }
            print("model download failed:", e)

    async def new_chat(self, request):
        self._autosave(force=True)
        self.agent.reset()
        self._chat_name = None
        self._last_save = 0.0
        return web.json_response({"ok": True})

    def _autosave(self, force=False):
        """Persist the active chat so it shows under Recent conversations.
        Writes are throttled to the configured interval; force=True flushes
        before the chat is replaced (new chat, resume, workspace switch)."""
        msgs = self.agent.messages
        if len(msgs) < 3 or self.autosave_minutes <= 0:
            return
        now = time.time()
        if (
            not force
            and self._chat_name
            and now - self._last_save < self.autosave_minutes * 60
        ):
            return
        if not self._chat_name:
            self._chat_name = "chat-" + time.strftime("%Y%m%d-%H%M%S")
        try:
            session_mod.save(
                self.agent.root,
                msgs,
                meta={
                    "title": session_mod.chat_title(msgs),
                    "n_messages": len(msgs),
                    "via": "webui",
                },
                filename=self._chat_name,
            )
            self._last_save = now
        except OSError:
            pass

    @staticmethod
    def _history_view(messages):
        """Compact transcript for re-rendering a resumed chat."""
        out = []
        for m in messages or []:
            role = m.get("role")
            if role in ("system", "tool"):
                continue
            content = (m.get("content") or "").strip()
            if role == "user" and content.startswith("<tool_results>"):
                continue
            if not content:
                continue
            out.append({"role": role, "text": content[:4000]})
        return out[-60:]

    async def resume(self, request):
        data = await request.json()
        name = data.get("name")
        path = (
            os.path.join(session_mod.sessions_dir(self.agent.root), name)
            if name
            else session_mod.latest(self.agent.root)
        )
        if not path or not os.path.isfile(path):
            return web.json_response({"error": "not found"}, status=404)
        self._autosave(force=True)
        data = session_mod.load(path)
        self.agent.messages = data["messages"]
        self._chat_name = name or os.path.basename(path)
        self._last_save = 0.0
        return web.json_response(
            {
                "ok": True,
                "messages": len(self.agent.messages),
                "history": self._history_view(self.agent.messages),
            }
        )

    async def delete_session(self, request):
        data = await request.json()
        name = os.path.basename(str(data.get("name", "")))
        path = os.path.join(session_mod.sessions_dir(self.agent.root), name)
        if not name.endswith(".json") or not os.path.isfile(path):
            return web.json_response({"error": "not found"}, status=404)
        os.remove(path)
        if self._chat_name == name:
            self.agent.reset()
            self._chat_name = None
            self._last_save = 0.0
        return web.json_response({"ok": True})

    async def save(self, request):
        path = session_mod.save(
            self.agent.root,
            self.agent.messages,
            meta={"model": self.cfg["model"], "via": "webui"},
        )
        return web.json_response({"path": os.path.relpath(path, self.agent.root)})

    async def pending(self, request):
        with self._pending_lock:
            items = [
                {"id": i["id"], "risk": i["risk"], "reasons": i["reasons"],
                 "command": i["command"]}
                for i in self._pending.values()
            ]
        return web.json_response({"pending": items})

    async def decision(self, request):
        data = await request.json()
        aid = str(data.get("id", ""))
        allow = bool(data.get("allow"))
        with self._pending_lock:
            item = self._pending.get(aid)
        if item is None:
            return web.json_response({"error": "no such approval"}, status=404)
        item["result"]["allow"] = allow
        item["event"].set()
        return web.json_response({"ok": True})

    async def transcribe(self, request):
        audio = await request.read()
        if not audio:
            return web.json_response({"error": "empty audio"}, status=400)
        mime = request.headers.get("Content-Type", "")
        try:
            text = await asyncio.to_thread(stt.transcribe, audio, mime)
        except Exception as e:
            return web.json_response(
                {"error": f"{type(e).__name__}: {e}"}, status=500
            )
        return web.json_response({"text": text})

    async def chat(self, request):
        msg = request.query.get("message", "").strip()
        if not msg:
            return web.Response(status=400, text="empty message")
        resp = web.StreamResponse(
            headers={
                "Content-Type": "text/event-stream",
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
            }
        )
        await resp.prepare(request)

        loop = asyncio.get_running_loop()
        q: asyncio.Queue = asyncio.Queue()
        self._active_queue = q

        def emit(kind, data):
            payload = {"type": kind}
            if isinstance(data, dict):
                payload.update(data)
            elif isinstance(data, str):
                payload["text"] = data
            try:
                loop.call_soon_threadsafe(q.put_nowait, payload)
            except RuntimeError:
                pass

        async def stream():
            try:
                async with self._chat_lock:
                    self.agent.on_event = emit
                    reply = await asyncio.to_thread(
                        self.agent.run_turn, msg
                    )
                    self._autosave()
                    await q.put({"type": "done", "reply": reply or ""})
            except Exception as e:  # surface to UI, never crash server
                await q.put({"type": "error", "message": f"{type(e).__name__}: {e}"})
            finally:
                self.agent.on_event = lambda k, d: None
                await q.put(None)

        task = asyncio.create_task(stream())
        try:
            while True:
                item = await q.get()
                if item is None:
                    break
                await resp.write(
                    f"data: {json.dumps(item, ensure_ascii=False)}\n\n".encode()
                )
        finally:
            await task
            self._active_queue = None
        return resp


async def _rescan_loop(app):
    """Background intake rescan so workspace context stays fresh without
    touching the chat."""
    ui = app["ui"]
    while True:
        await asyncio.sleep(60)
        try:
            await asyncio.to_thread(ui.agent.rescan)
        except Exception:
            pass


def create_app(cfg):
    ui = WebUI(cfg)
    app = web.Application()
    app["ui"] = ui
    app.router.add_get("/", ui.index)
    app.router.add_get("/api/status", ui.status)
    app.router.add_get("/api/history", ui.history)
    app.router.add_get("/api/pending", ui.pending)
    app.router.add_get("/api/chat", ui.chat)
    app.router.add_post("/api/mode", ui.set_mode)
    app.router.add_post("/api/workspace", ui.set_workspace)
    app.router.add_post("/api/pick_workspace", ui.pick_workspace)
    app.router.add_post("/api/new", ui.new_chat)
    app.router.add_post("/api/save", ui.save)
    app.router.add_post("/api/delete_session", ui.delete_session)
    app.router.add_get("/api/settings", ui.get_settings)
    app.router.add_post("/api/settings", ui.set_settings)
    app.router.add_get("/api/skills", ui.list_skills)
    app.router.add_post("/api/skills", ui.set_skills)
    app.router.add_get("/api/model_status", ui.model_status)
    app.router.add_post("/api/model_download", ui.model_download)
    app.router.add_get("/api/sessions", ui.sessions)
    app.router.add_post("/api/resume", ui.resume)
    app.router.add_post("/api/decision", ui.decision)
    app.router.add_post("/api/transcribe", ui.transcribe)
    return app


def _project_root():
    return cfgmod.ROOT


def _server_health(cfg):
    try:
        urllib.request.urlopen(
            cfg["base_url"].rsplit("/v1", 1)[0] + "/health", timeout=2
        )
        return True
    except Exception:
        return False


def _ensure_server(root, cfg):
    """Start llama-server if the configured local backend is down."""
    if _server_health(cfg):
        print("llama-server already healthy - reusing it")
        return
    exe = os.path.join(root, "applications", "llama_cpp", "llama-server.exe")
    model = os.path.join(
        root, "models", "coding", "Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf"
    )
    if not (os.path.isfile(exe) and os.path.isfile(model)):
        print("llama-server/model not found under", root)
        return
    os.makedirs(os.path.join(root, "logs"), exist_ok=True)
    with open(os.path.join(root, "logs", "llama-server.log"), "ab") as log:
        subprocess.Popen(
            [
                exe, "-m", model, "-ngl", "99", "-c", "32768",
                "-b", "512", "-ub", "512",
                "--cache-type-k", "q8_0", "--cache-type-v", "q8_0",
                "-fa", "on", "--port", "8090", "--host", "127.0.0.1",
            ],
            cwd=root, stdout=log, stderr=log,
            creationflags=subprocess.DETACHED_PROCESS
            | subprocess.CREATE_NEW_PROCESS_GROUP,
        )
    print("starting llama-server on :8090 ...")
    for _ in range(180):
        time.sleep(2)
        if _server_health(cfg):
            print("server ready")
            return
    print("WARNING: llama-server did not become healthy")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="zcoder", description="Z Coder web UI")
    ap.add_argument("--port", type=int, default=8091)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--workspace", default=None)
    ap.add_argument("--model", default=None)
    ap.add_argument("--base-url", default=None)
    args = ap.parse_args(argv)

    cfg = cfgmod.load_config(
        {
            "base_url": args.base_url,
            "model": args.model,
            "workspace": args.workspace,
        }
    )
    app = create_app(cfg)
    ui = app["ui"]

    async def on_startup(app):
        ui.bind_loop(asyncio.get_running_loop())
        asyncio.create_task(_rescan_loop(app))

    app.on_startup.append(on_startup)
    host = "127.0.0.1" if "localhost" in args.host else args.host
    url = f"http://{host}:{args.port}"
    print(
        f"Z Coder Web UI on {url} - "
        f"model={cfg['model']} mode={ui.agent.command_mode} ws={ui.agent.root}"
    )
    root = _project_root()
    if any(h in cfg["base_url"] for h in ("127.0.0.1", "localhost")):
        _ensure_server(root, cfg)
    if getattr(sys, "frozen", False):
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    web.run_app(app, host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
