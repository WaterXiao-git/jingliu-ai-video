'use strict';
window.JingliuAuto = (() => {
  const data={project:null,config:null,publicCorpus:null,memories:[],styles:[],memoryOffset:0,runs:[],run:null,events:[],learning:[],learningFiles:[],tab:'create',loading:false,editingBrief:false};
  const labels={expanding:'拓展创意',awaiting_confirmation:'等待你确认',planning:'团队策划',producing:'本地制作',reviewing:'独立审阅',reworking:'定向返工',needs_attention:'需要处理',interrupted:'已保存检查点',cancelling:'正在停止',cancelled:'已停止',done:'合格交付'};
  const names={expander:'创意顾问',director:'总导演',writer:'编剧',camera:'摄影',scene:'美术',continuity:'衔接',sound:'声音',audience:'观众',jingliu:'镜流引擎',system:'系统',user:'你',team:'创作团队'};
  const dims={completeness:'画面与内容完整度',aesthetics:'观感与美术',continuity:'跨镜连续性',pacing:'节奏',audio_visual:'音画与字幕'};
  const active=r=>r&&['expanding','planning','producing','reviewing','reworking','cancelling'].includes(r.state);
  const pretty=v=>JSON.stringify(v,null,2);
  const autoButton=(label,action,attrs='',tone='quiet')=>`<button type="button" class="button ${tone}" data-auto="${action}" ${attrs}>${esc(label)}</button>`;
  const route=r=>`/projects/${r.project_id}/autopilot/runs/${r.id}`;
  const input=(name,value,attrs='')=>textInput(name,value,attrs);

  function page() {
    const p=state.project;
    if(!p)return empty('先创建一个项目','添加需要保留的角色与场景参考图，再打开多 Agent 创作。');
    const tabs=[['create','想法与确认'],['monitor','团队与审阅'],['memory','偏好与经验'],['settings','模型与预算']];
    return title('06 / AUTONOMOUS STUDIO','多 Agent 创作室','从一个想法出发，让创作团队协作，直到成片通过审阅。')+
      `<div class="auto-tabs" role="tablist" aria-label="创作室栏目">${tabs.map(([id,label])=>autoButton(label,'tab',`data-tab="${id}" role="tab" aria-selected="${data.tab===id}"`,data.tab===id?'primary':'quiet')).join('')}</div>`+
      `<div id="auto-view">${!data.config||data.project!==p.id?'<div class="loading">正在读取创作配置…</div>':view()}</div>`;
  }
  function view(){return ({create:createView,monitor:monitorView,memory:memoryView,settings:settingsView}[data.tab]||createView)();}
  function paint(){const el=$('#auto-view');if(el)el.innerHTML=view();}
  function createView(){
    const r=data.run;
    const form=`<form id="auto-create" data-auto-form>
      ${field('你的想法',textarea('idea','',4,'比如：用两个可爱角色，讲清楚刷短视频时为什么越刷越焦虑。')+'','')}
      <div class="field-row">${field('主题标签',input('topic','科普','required maxlength="120"'),'同主题才能继承所选风格包。')}${field('总时长 / 秒',input('seconds',30,'type="number" min="2" max="120" step="0.5" required'))}${field('镜头数',input('shot_count',5,'type="number" min="1" max="12" required'))}</div>
      <div class="field-row">${field('声音',`<select name="audio"><option value="tts">本地配音与字幕</option><option value="silent">无声视频</option></select>`)}${field('默认声线',`<select name="voice">${options(Object.entries(state.status.voices||{'local-zh-female':'本地中文女声'}),'local-zh-female')}</select>`)}${field('画面规格',`<select name="quality"><option value="normal">标准</option><option value="quick">快速试拍</option><option value="detail">精细</option></select>`)}</div>
      <label class="field"><span><input type="checkbox" name="hybrid_render"> 混合渲染（实验）</span><small>仅允许导演将不需要动作的静态 cut 镜头交给 CPU；仍完整审核，画面返工自动升级为视频。</small></label>
      <label class="field"><span><input type="checkbox" name="technical_first"> 技术检测优先（实验）</span><small>明显不合格的候选先修复，再进行完整独立视觉审阅；仅画外旁白错误时可保留画面重做配音。</small></label>
      <label class="field"><span><input type="checkbox" name="free_end_frame"> 自由尾帧（实验）</span><small>仅未指定尾帧的动态 H3 镜头不再默认回到首帧；明确尾帧与草图保留原工作流。</small></label>
      <label class="field"><span><input type="checkbox" name="motion_first_reuse"> 纯运镜返工复用首帧（实验）</span><small>仅有明确运镜问题且构图未变时，尝试保留首帧；失败则恢复完整返工。</small></label>
      <label class="field"><span><input type="checkbox" name="omit_h3_audio"> 跳过 H3 原声解码（实验）</span><small>独立配音或静音时可选；生成的镜头不保留原声。采样参数不变。</small></label>
      <label class="field"><span><input type="checkbox" name="reuse_reference"> 快速试拍直用单张参考图</span><small>仅快速试拍、首次制作且单一参考时可跳过首帧重绘；可能影响构图，仍接受完整审核。正式制作及视觉返工重新设计首帧。</small></label>
      ${field('继承的风格',`<select name="inherit_style"><option value="">新风格，不继承</option>${data.styles.map(m=>`<option value="${m.id}">${esc(m.topic+' · '+m.name)}</option>`).join('')}</select>`)}
      <label class="auto-check"><input type="checkbox" name="inherit_project_memory">继承本项目同主题的偏好与观看记录</label>
      <p class="subtle">将创建独立项目，并复制下方选中的参考图。原项目保留。未选风格时，不读取其他项目的内容。</p>
      <div class="auto-refs">${state.project.assets.map(a=>`<label class="auto-ref"><input type="checkbox" name="asset_ids" value="${a.id}" checked>${thumbnail(a.image)}<span>${esc(a.name)}</span></label>`).join('')||'<p class="subtle">暂无参考素材，团队会自行设计并生成统一参考图。</p>'}</div>
      <div class="notice">模型会收到本次需求、选中的参考内容与成片审阅抽帧；带台词时 ASR 会收到成片音频片段。API Key 仅保存在本机或环境变量中。没有后台回传。</div>
      <button class="button primary" type="submit" ${!data.config.text.has_key?'disabled':''}>拓展想法，交给我确认</button>
      ${!data.config.text.has_key?'<p class="subtle">先在“模型与预算”填写 API Key；本机兼容服务可使用任意占位 Key。</p>':''}</form>`;
    const b=r?.brief;
    const confirm=r?.state==='awaiting_confirmation'?panel('请确认完整想法',`<p>逐项修改到满意为止。这一版将作为整个团队和最终观众的验收标准。</p><form id="auto-confirm" data-auto-form>
      ${field('作品标题',input('title',b.title,'required maxlength="1000"'))}
      ${field('完整想法',textarea('summary',b.summary,5))}
      <div class="field-row">${field('视频类型',`<select name="genre">${options(['科普','剧情','广告','治愈','悬疑','喜剧','纪录','音乐','动画','旅行','教程','其他'].map(s=>[s,s]),b.genre)}</select>`)}${field('目标观众',input('audience',b.audience,'required'))}</div>
      ${field('画面风格',textarea('style',b.style,3))}${field('结尾与收束',textarea('ending',b.ending,2))}
      ${field('逐项验收要求（每行一条）',textarea('requirements',b.requirements.map(x=>x.text).join('\n'),7),'导演和独立观众会对照每一条要求检查实际成片。')}
      ${field('补充假设（每行一条，可删除）',textarea('assumptions',b.assumptions.join('\n'),3),'这些是创意顾问补全的设定，请确认符合你的想法。')}
      <p class="subtle">${esc(r.options.seconds)} 秒 · ${r.options.shot_count} 镜 · ${esc(r.aspect)} · ${r.options.audio==='tts'?'配音字幕':'无声'}${r.options.reuse_reference?' · 快速首帧直用':''}。${r.options.hybrid_render?' 混合渲染实验。':''}${r.options.omit_h3_audio?' 跳过原声解码。':''}${r.options.technical_first?' 技术检测优先。':''}${r.options.free_end_frame?' 自由尾帧实验。':''}${r.options.motion_first_reuse?' 运镜返工复用实验。':''}需改变时长或镜头数时，请停止并创建新任务。</p>
      <div class="actions"><button type="submit" class="button primary">确认需求，开始自动制作</button>${autoButton('停止此任务','cancel')}</div></form>`):'';
    return `<div class="auto-hero"><span class="auto-orb">✦</span><div><h2>一个想法，一支创作团队</h2><p>你确认故事与要求。导演组织编剧、摄影、美术、衔接和声音协作，监督员检查每项交付，独立观众决定是否合格。</p></div></div>`+
      (r?`<div class="notice">最近任务：${esc(labels[r.state]||r.state)} · ${esc(r.message)} ${autoButton('查看团队','monitor')}</div>`:'')+confirm+panel('开始一次新创作',form);
  }
  function monitorView(){
    const r=data.run;
    if(!r)return empty('还没有创作任务','先输入想法并确认需求。',autoButton('去输入想法','create'));
    const stages=['expanding','awaiting_confirmation','planning','producing','reviewing','done'];
    const report=r.reports?.at(-1);
    return `<div class="auto-run-select"><label>创作记录 <select id="auto-run">${data.runs.map(x=>`<option value="${x.id}"${x.id===r.id?' selected':''}>${esc(x.brief?.title||x.idea.slice(0,30))} · ${esc(labels[x.state]||x.state)}</option>`).join('')}</select></label></div>`+
      `<div id="auto-monitor">${monitorBody(r,stages,report)}</div>`;
  }
  function monitorBody(r,stages,report){
    const terminal=['done','needs_attention','interrupted','cancelled'].includes(r.state);
    const controls=(['needs_attention','interrupted'].includes(r.state)&&!r.review_exhausted?autoButton('从检查点继续','resume','','primary'):'')+(!['done','cancelled'].includes(r.state)?autoButton('停止分发','cancel'):'')+(r.state==='awaiting_confirmation'?autoButton('确认需求','create','','primary'):'');
    const progress=`<div class="auto-stages">${stages.map((s,i)=>`<div class="${r.state===s?'current':''}"><small>0${i+1}</small><span>${esc(labels[s])}</span></div>`).join('')}</div>`;
    const rows=report?.audience?Object.entries(dims).map(([key,label])=>`<div class="auto-score"><span>${label}</span><strong>${Number(report.audience.scores[key]).toFixed(0)}<small>/100</small></strong><progress max="100" value="${report.audience.scores[key]}"></progress></div>`).join(''):'';
    const feedback=(r.feedback||[]).map(i=>`<li><strong>${esc(names[i.owner]||i.owner)} ${esc(i.shot_ids.join('、'))}</strong> ${esc(i.message)}</li>`).join('');
    const result=r.delivery||r.export;
    return panel(labels[r.state]||r.state,`<p role="status" aria-live="polite">${esc(r.message)}</p>${progress}<div class="auto-stats"><span>第 ${r.revision+1} 版</span><span>${r.usage.calls} 次 API</span><span>${r.usage.tokens.toLocaleString()} Token</span><span>估算 $${r.usage.cost_usd.toFixed(4)}</span><span>${r.usage.generations} 次本地生成</span></div><div class="actions">${controls}</div>`)+
      `<div class="auto-team">${['director',...Object.keys(names).filter(k=>['writer','camera','scene','continuity','sound','audience'].includes(k))].map(role=>`<div><span class="auto-avatar">${esc(names[role].slice(0,1))}</span><strong>${esc(names[role])}</strong><small>${role==='audience'?'独立判定':'独立交付与评估'}</small></div>`).join('')}</div>`+
      (report?.audience?panel('观众审阅评分',`<div class="auto-scores">${rows}</div><p>${esc(report.audience.summary)}</p><p class="subtle">合格要求：每项≥${report.threshold}，全部需求满足，所有岗位与技术检测通过。${esc(report.technical.sync_scope)}</p><details><summary>逐项需求验收</summary>${report.audience.requirements.map(item=>`<article class="auto-requirement">${badge(item.met?'满足':'未满足',item.met?'good':'fail')}<strong>${esc(r.brief.requirements.find(x=>x.id===item.id)?.text||item.id)}</strong><p>${esc(item.evidence)}</p></article>`).join('')}</details><details><summary>各岗位与技术检测详情</summary><pre>${esc(pretty(report))}</pre></details>${autoButton('下载审阅报告','report')}`):report?panel('技术检测未通过',`<p>${esc(report.deferred_reason||'视觉审阅尚未完成。')}</p><details><summary>技术检测详情</summary><pre>${esc(pretty(report.technical))}</pre></details>${autoButton('下载审阅报告','report')}`):'')+
      (feedback?panel('返工反馈',`<ul class="auto-feedback">${feedback}</ul>`):'')+
      (result?panel(r.state==='done'?'已通过审阅，可交付':'待通过的候选视频',`<video class="auto-video" controls preload="metadata" src="${media(result.file,r.project_id)}"></video><div class="actions"><a class="button quiet" href="${media(result.file,r.project_id)}" download>下载${r.state==='done'?'成片':'候选片'}</a>${result.subtitle?`<a class="button quiet" href="${media(result.subtitle,r.project_id)}" download>下载字幕</a>`:''}${r.state==='done'?autoButton('保存项目风格包','style')+autoButton('发布到本机共用风格','global-style'):''}</div>`):'')+
      panel('团队通信与交付日志',`<ol class="auto-events">${data.events.slice(-60).reverse().map(e=>`<li><span class="mono">#${e.sequence} ${date(e.time)}</span><strong>${esc(names[e.sender]||e.sender)} → ${esc(names[e.recipient]||e.recipient)}</strong><small>${esc(e.kind)}</small><pre>${esc(typeof e.content==='string'?e.content:pretty(e.content))}</pre></li>`).join('')||'<li>等待第一项交付…</li>'}</ol>`);
  }
  function memoryView(){return `<div class="notice">共用记忆属于这台电脑的工作区，所有本机项目可用；项目记忆仅对当前项目和所选同主题继承生效。通过审阅的作品会积累项目经验。</div>`+
    panel('预置公开观众经验',`<p>已附带 FETV 的 <strong>${data.publicCorpus?.video_count||0} 个生成视频人工评价</strong>，对应 ${data.publicCorpus?.prompt_count||0} 组提示词、${data.publicCorpus?.human_assessment_count||0} 次人工评价。${data.config.public_experience?'已启用；确认需求时检索最多3组相关案例。':'已关闭；可在“模型与预算”重新启用。'}</p><p>保留原始静态质量、时序质量、内容对齐评分和来源，供导演与观众参考。它们不是你的私人观看历史，也不证明新片合格；没有音频、字幕或口型标注。</p><p class="subtle">本地参考包约0.5MB，无需另下载视频或模型。CC-BY-4.0 · Yuanxin Liu 等，2023。<a href="https://github.com/llyx97/FETV" target="_blank" rel="noopener noreferrer">数据与许可</a> · <a href="https://github.com/llyx97/FETV-EVAL" target="_blank" rel="noopener noreferrer">人工评价来源</a></p>`)+
    panel('让观众实际学习参考视频',`<p>选择自己有权使用的参考短片。系统读取实际画面和音轨，保存有来源、文件校验值与时间戳观察的记录，不会生成新视频或启动 H3。</p><label class="button quiet upload">选择参考视频（每段1–120秒）<input id="auto-watch-files" type="file" accept="video/mp4,video/webm,video/quicktime,video/x-matroska" multiple></label><p class="subtle">每批最多20段，总计最多500MB；文件先上传到当前本机项目。抽帧和勾选的音轨将发送到已配置的模型服务。</p><form id="auto-learn" data-auto-form><div class="field-row">${field('主题',input('topic','科普','required'))}${field('记录范围','<select name="scope"><option value="project">仅此项目</option><option value="global">本机共用经验</option></select>')}</div>${field('来源说明',input('provenance','','required placeholder="作品链接、自己的作品或授权样片来源" maxlength="900"'))}<label class="auto-check"><input type="checkbox" name="transcribe_audio" checked>转写实际音轨，帮助理解声音与画面</label><ul>${data.learningFiles.map(s=>`<li>${esc(s.name)}</li>`).join('')||'<li>尚未选择视频</li>'}</ul><button class="button primary" type="submit" ${!data.learningFiles.length?'disabled':''}>开始实际观看学习</button></form><div id="auto-learning-jobs">${learningJobs()}</div>`)+
    panel('记录偏好或导入经验',`<form id="auto-memory" data-auto-form><div class="field-row">${field('范围','<select name="scope"><option value="project">仅此项目</option><option value="global">本机共用</option></select>')}${field('类型','<select name="kind"><option value="preference">用户偏好</option><option value="viewing">观看记录</option><option value="style">风格描述</option></select>')}</div><div class="field-row">${field('主题',input('topic','科普','required'))}${field('名称',input('name','','required'))}</div>${field('偏好、观察或风格描述',textarea('content','喜欢年轻、活泼的声线。',4))}<div class="field-row">${field('观看来源（仅观看记录需填写）',input('source','','placeholder="作品链接或自己的观看笔记来源"'))}${field('视频类型（观看记录）',input('genre','科普'))}</div><button class="button primary" type="submit">保存记忆</button></form><hr><label class="button quiet upload">批量导入观看记录 JSON<input id="auto-import" type="file" accept="application/json,.json"></label><p class="subtle">每次最多2000条，支持导入自己的真实观看笔记。格式见使用文档。</p>`)+
    panel(`可见记忆 · 第 ${Math.floor(data.memoryOffset/200)+1} 页`,(data.memories.map(m=>`<article class="auto-memory"><div><strong>${esc(m.name)}</strong> ${badge(m.scope==='global'?'本机共用':'项目专属')}${badge(m.topic)} ${badge(m.kind)}</div><pre>${esc(pretty(m.content))}</pre>${autoButton('删除这条记忆','forget',`data-id="${m.id}"`)}</article>`).join('')||'<p>本页没有记忆。新主题会从干净上下文开始。</p>')+`<div class="actions">${autoButton('上一页','memory-page',`data-dir="-1" ${data.memoryOffset===0?'disabled':''}`)}${autoButton('下一页','memory-page',`data-dir="1" ${data.memories.length<200?'disabled':''}`)}</div>`);}
  function learningJobs(){return data.learning.map(job=>`<article class="auto-memory"><strong>${job.state==='done'?'学习完成':job.state==='learning'?'正在观看':esc(labels[job.state]||job.state)}</strong><p>${esc(job.message)}</p><small>已记录 ${job.next_source}/${job.sources.length} · ${job.usage.calls}次API · 估算 $${job.usage.cost_usd.toFixed(4)}</small><div class="actions">${['needs_attention','interrupted'].includes(job.state)?autoButton('继续学习','learning-resume',`data-id="${job.id}"`):''}${!['done','cancelled'].includes(job.state)?autoButton('停止学习','learning-cancel',`data-id="${job.id}"`):''}</div></article>`).join('');}
  function settingsView(){const cf=data.config;return panel('API 连接',`<p>默认使用 DeepSeek Flash 进行文本策划与看图审阅。模型 ID、兼容地址均可替换。填写后仅保存在本机，页面不会回显 Key。</p><form id="auto-config" data-auto-form>
    <label class="auto-check"><input type="checkbox" name="public_experience" ${cf.public_experience?'checked':''}>引用预置公开人工评价，帮助导演与观众比较质量标准</label><p class="subtle">最多检索3组相关案例随本次需求发给所选模型；与私人记忆分开。开关对新确认的任务生效。</p>
    ${['text','vision'].map(profile=>`<h3>${profile==='text'?'策划与协作模型':'独立视觉审阅模型'}</h3><div class="field-row">${field('API 地址',input(profile+'_base',cf[profile].base_url,'required'))}${field('模型 ID',input(profile+'_model',cf[profile].model,'required'))}</div>${field('API Key',`<input name="${profile}_key" type="password" autocomplete="new-password" placeholder="${cf[profile].has_key?'已配置；留空保留':'填写 Key；视觉留空可复用相同环境变量对应的文本 Key'}">`)}`).join('')}
    <h3>可选轻量协作模型</h3>${field('同一文本 API 下的小模型 ID',input('worker_model',cf.text.worker_model||'','placeholder="留空沿用主模型"'),'只用于五个岗位首次提出方案；监督员和总导演仍用主模型，监督拒绝后升级主模型重试。')}
    <div class="field-row">${field('小模型输入 / 百万Token',input('worker_input_price',cf.text.worker_input_price??cf.text.input_price,'type="number" min="0" step="0.001"'))}${field('小模型输出 / 百万Token',input('worker_output_price',cf.text.worker_output_price??cf.text.output_price,'type="number" min="0" step="0.001"'))}</div>
    <h3>实际语音审阅 ASR</h3>${field('语音识别完整地址',input('asr_url',cf.asr.url,'required'))}<div class="field-row">${field('请求格式',`<select name="asr_format">${options([['deepseek','DeepSeek tools/asr'],['openai','OpenAI 兼容 audio/transcriptions']],cf.asr.format)}</select>`)}${field('ASR 模型（兼容格式填写）',input('asr_model',cf.asr.model))}</div>${field('ASR Key',`<input name="asr_key" type="password" autocomplete="new-password" placeholder="留空可复用同环境变量对应的文本 Key">`)}
    <h3>每次创作预算</h3><div class="field-row">${field('调用次数',input('max_calls',cf.limits.max_calls,'type="number" min="5" max="500"'))}${field('Token 上限',input('max_tokens',cf.limits.max_tokens,'type="number" min="1000" max="2000000"'))}${field('估算美元上限',input('max_cost_usd',cf.limits.max_cost_usd,'type="number" min="0.01" max="1000" step="0.01"'))}</div><div class="field-row">${field('本地生成次数',input('max_generations',cf.limits.max_generations,'type="number" min="1" max="200"'))}${field('最多返工轮数',input('max_revisions',cf.limits.max_revisions,'type="number" min="0" max="5"'))}${field('云端 Agent 并发',input('parallel_agents',cf.limits.parallel_agents,'type="number" min="1" max="6"'))}</div>
    <details><summary>配置计价（美元；用于保守估算）</summary><div class="field-row">${field('文本输入 / 百万Token',input('text_input',cf.text.input_price,'type="number" min="0" step="0.001"'))}${field('文本输出 / 百万Token',input('text_output',cf.text.output_price,'type="number" min="0" step="0.001"'))}</div><div class="field-row">${field('视觉输入 / 百万Token',input('vision_input',cf.vision.input_price,'type="number" min="0" step="0.001"'))}${field('视觉输出 / 百万Token',input('vision_output',cf.vision.output_price,'type="number" min="0" step="0.001"'))}${field('ASR / 小时',input('asr_price',cf.asr.price_per_hour,'type="number" min="0" step="0.001"'))}</div></details>
    <p class="subtle">按所填价格和实际 Token 估算，不等同提供商账单。请求发出前会预留费用；失败请求按预留计入预算。本地生成始终串行。</p><div class="actions"><button class="button primary" type="submit">保存配置</button>${autoButton('检查连接与模型列表','check')}${autoButton('清除本机保存的 Key','clear-keys')}</div></form>`);}
  async function load(){
    if(!state.project||data.loading)return;
    data.loading=true;const pid=state.project.id;
    try{
      if(data.project!==pid)data.memoryOffset=0;
      const [config,memories,runs,learning,styles,publicCorpus]=await Promise.all([api('/autopilot/config'),api(`/projects/${pid}/autopilot/memory?offset=${data.memoryOffset}`),api(`/projects/${pid}/autopilot/runs`),api(`/projects/${pid}/autopilot/learning`),api(`/projects/${pid}/autopilot/memory?kind=style`),api('/autopilot/experience')]);
      if(state.project?.id!==pid)return;
      const old=data.run?.id;if(data.project!==pid)data.learningFiles=[];Object.assign(data,{project:pid,config,publicCorpus,memories,styles,runs,learning,run:runs.find(r=>r.id===old)||runs[0]||null});
      if(data.run){const detail=await api(route(data.run));data.run=detail.run;data.events=detail.events;}else data.events=[];
      paint();
    }finally{data.loading=false;if(state.project?.id!==pid&&state.page==='autopilot')queueMicrotask(()=>load().catch(e=>notify(e.message,true)));}
  }
  function activate(){if(data.project!==state.project?.id||!data.config)load().catch(e=>notify(e.message,true));}
  async function submit(form){
    if(!form.reportValidity())return;
    const f=Object.fromEntries(new FormData(form));
    if(form.id==='auto-create'){
      const r=await api(`/projects/${state.project.id}/autopilot/runs`,'POST',{...f,seconds:Number(f.seconds),shot_count:Number(f.shot_count),asset_ids:new FormData(form).getAll('asset_ids'),reuse_reference:form.elements.reuse_reference.checked,hybrid_render:form.elements.hybrid_render.checked,omit_h3_audio:form.elements.omit_h3_audio.checked,technical_first:form.elements.technical_first.checked,free_end_frame:form.elements.free_end_frame.checked,motion_first_reuse:form.elements.motion_first_reuse.checked,inherit_project_memory:form.elements.inherit_project_memory.checked});
      data.run=r;data.tab='monitor';await loadProjects();await openProject(r.project_id,'autopilot');await load();
    }else if(form.id==='auto-confirm'){
      const lines=v=>v.split('\n').map(x=>x.trim()).filter(Boolean);
      const brief={...data.run.brief,title:f.title,summary:f.summary,genre:f.genre,audience:f.audience,style:f.style,ending:f.ending,
        requirements:lines(f.requirements).map((text,i)=>({id:'R'+(i+1),text})),assumptions:lines(f.assumptions)};
      await api(route(data.run)+'/confirm','POST',{version:data.run.brief_version,brief});data.tab='monitor';data.editingBrief=false;await load();
    }else if(form.id==='auto-config'){
      const body={limits:{},public_experience:form.elements.public_experience.checked};
      for(const p of ['text','vision']){body[p]={base_url:f[p+'_base'],model:f[p+'_model'],input_price:Number(f[p+'_input']),output_price:Number(f[p+'_output'])};if(f[p+'_key'])body[p].api_key=f[p+'_key'];}
      Object.assign(body.text,{worker_model:f.worker_model,worker_input_price:Number(f.worker_input_price),worker_output_price:Number(f.worker_output_price)});
      body.asr={url:f.asr_url,format:f.asr_format,model:f.asr_model,price_per_hour:Number(f.asr_price)};if(f.asr_key)body.asr.api_key=f.asr_key;
      for(const k of Object.keys(data.config.limits))body.limits[k]=Number(f[k]);
      data.config=await api('/autopilot/config','POST',body);paint();notify('模型与预算已保存');
    }else if(form.id==='auto-memory'){
      const content=f.kind==='viewing'?{source:f.source,genre:f.genre,lessons:f.content}:f.kind==='style'?{style_bible:f.content}:{preference:f.content};
      await api(`/projects/${state.project.id}/autopilot/memory`,'POST',{...f,content});await load();notify('记忆已保存');
    }else if(form.id==='auto-learn'){
      await api(`/projects/${state.project.id}/autopilot/learning`,'POST',{topic:f.topic,scope:f.scope,
        transcribe_audio:form.elements.transcribe_audio.checked,sources:data.learningFiles.map(s=>({...s,provenance:f.provenance+' · '+s.name}))});
      data.learningFiles=[];await load();notify('已开始实际审阅参考视频');
    }
  }
  async function action(el){const act=el.dataset.auto;
    if(['tab','create','monitor'].includes(act)){data.tab=el.dataset.tab||act;render();return;}
    if(act==='check'){const r=await api('/autopilot/check','POST',{});notify(Object.entries(r.results).map(([k,v])=>k+'：'+v).join('；'));return;}
    if(act==='clear-keys'){if(confirm('清除本机保存的三个 Key？环境变量中的 Key 需自行移除。')){data.config=await api('/autopilot/config','POST',{text:{api_key:''},vision:{api_key:''},asr:{api_key:''}});paint();}return;}
    if(act==='forget'){await api(`/projects/${state.project.id}/autopilot/memory/${el.dataset.id}`,'DELETE');await load();return;}
    if(act==='memory-page'){data.memoryOffset=Math.max(0,data.memoryOffset+Number(el.dataset.dir)*200);await load();return;}
    if(act==='learning-resume'||act==='learning-cancel'){await api(`/projects/${state.project.id}/autopilot/runs/${el.dataset.id}/${act==='learning-resume'?'resume':'cancel'}`,'POST',{});await load();return;}
    if(act==='report'){const blob=new Blob([pretty(data.run.reports)],{type:'application/json'});const u=URL.createObjectURL(blob);const a=document.createElement('a');a.href=u;a.download='jingliu-review.json';a.click();setTimeout(()=>URL.revokeObjectURL(u),1000);return;}
    if(['style','global-style'].includes(act)){await api(route(data.run)+'/style','POST',{scope:act==='global-style'?'global':'project'});await load();notify('风格包已保存，可在同主题新创作中显式选择');return;}
    if(['resume','cancel'].includes(act)){await api(route(data.run)+'/'+act,'POST',{});await load();}
  }
  document.addEventListener('click',e=>{const el=e.target.closest('button[data-auto]');if(el&&!el.disabled)runAction(el,()=>action(el));});
  document.addEventListener('input',e=>{if(e.target.closest('#auto-confirm'))data.editingBrief=true;});
  document.addEventListener('change',e=>{
    if(e.target.id==='auto-watch-files'&&e.target.files.length)runAction(e.target,async()=>{
      const files=[...e.target.files];if(files.length>20||files.reduce((n,f)=>n+f.size,0)>500*1024*1024)throw Error('每批最多20段，合计最多500MB');
      const pid=state.project.id;data.learningFiles=[];
      try{for(const file of files){const form=new FormData();form.set('file',file);notify('正在导入 '+file.name);const result=await api(`/projects/${pid}/upload`,'POST',form);data.learningFiles.push({file:result.file,name:file.name.slice(0,100)});}}
      finally{paint();}notify('视频已导入本机，填写来源后开始观看学习');
    });
    if(e.target.id==='auto-run'){runAction(e.target,async()=>{data.run=data.runs.find(r=>r.id===e.target.value);const d=await api(route(data.run));data.run=d.run;data.events=d.events;paint();});}
    if(e.target.id==='auto-import'&&e.target.files[0])runAction(e.target,async()=>{if(e.target.files[0].size>20*1024*1024)throw Error('导入文件最多20MB');const items=JSON.parse(await e.target.files[0].text());await api(`/projects/${state.project.id}/autopilot/memory`,'POST',{items});await load();notify('记录已导入');});
  });
  setInterval(async()=>{
    if(state.page!=='autopilot'||!data.run||document.hidden||state.busy||data.loading)return;
    if(!active(data.run))return;
    try{const d=await api(route(data.run));data.run=d.run;data.events=d.events;const idx=data.runs.findIndex(r=>r.id===d.run.id);if(idx>=0)data.runs[idx]=d.run;
      if(data.tab==='monitor'){const el=$('#auto-monitor');if(el)el.innerHTML=monitorBody(d.run,['expanding','awaiting_confirmation','planning','producing','reviewing','done'],d.run.reports?.at(-1));}
      else if(data.tab==='create'&&d.run.state==='awaiting_confirmation'&&!data.editingBrief)paint();
    }catch(e){notify(e.message,true);}
  },2500);
  setInterval(async()=>{
    if(state.page!=='autopilot'||data.tab!=='memory'||!data.project||state.busy||data.loading||document.hidden||!data.learning.some(j=>['learning','planning','cancelling'].includes(j.state)))return;
    try{const before=data.learning.filter(j=>j.state==='done').length;data.learning=await api(`/projects/${data.project}/autopilot/learning`);const el=$('#auto-learning-jobs');if(el)el.innerHTML=learningJobs();
      if(data.learning.filter(j=>j.state==='done').length>before){data.memories=await api(`/projects/${data.project}/autopilot/memory`);notify('新的真实观看记录已写入经验库，重新打开本页可查看。');}
    }catch(e){notify(e.message,true);}
  },2500);
  return {page,activate,submit};
})();
