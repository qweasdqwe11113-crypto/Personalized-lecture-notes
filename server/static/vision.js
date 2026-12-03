"use strict";
let visualOrder=[], visualSnapshot=[], visualListVersion=0, uploadImagesVersion=0;
window.selectedVisualAnalyses = () => {const checked=Array.from(document.querySelectorAll('#visual-evidence-options input:checked'), n=>n.value);visualOrder=[...visualOrder.filter(id=>checked.includes(id)),...checked.filter(id=>!visualOrder.includes(id))];return [...visualOrder];};
function restoreVisualSelection(evidence){visualSnapshot=evidence;visualOrder=evidence.map(v=>v.id);const ids=new Set(visualOrder);for(const n of document.querySelectorAll('#visual-evidence-options input'))n.checked=ids.has(n.value);for(const v of evidence){if(!Array.from(document.querySelectorAll('#visual-evidence-options input')).some(n=>n.value===v.id)){const label=el('label',undefined,'visual-option');const n=el('input');n.type='checkbox';n.value=v.id;n.checked=true;n.disabled=busy;n.onchange=updateVisualSelectionCount;label.append(n,document.createTextNode(v.label+' · 历史所选解析'));$('visual-evidence-options').append(label);}}updateVisualSelectionCount();}
function updateVisualSelectionCount() {
  const count = selectedVisualAnalyses().length;
  $('visual-selection-count').textContent = count ? `已选 ${count} / 4 张` : '未选择 · 选填，最多 4 张';
}
async function refreshVisualEvidence() {
  const container = $('visual-evidence-options');
  const version=++visualListVersion;
  $('visual-evidence-status').textContent='';
  try {
    const data = await api('/api/vision/analyses');
    if(version!==visualListVersion)return;
    if(!Array.isArray(data.analyses))throw new Error('图片解析列表格式无效。');
    const selected = new Set(selectedVisualAnalyses());
    for(const v of visualSnapshot)if(!data.analyses.some(a=>a.id===v.id))data.analyses.push(v);
    container.replaceChildren();
    if (!data.analyses.length) container.append(el('p', '尚无图片解析，请先到「上传资料」上传并识读。', 'helper'));
    for (const item of data.analyses) {
      const label = el('label', undefined, 'visual-option');
      const checkbox = el('input'); checkbox.type = 'checkbox'; checkbox.value = item.id; checkbox.checked = selected.has(item.id); checkbox.disabled = busy;
      checkbox.onchange = () => { if (selectedVisualAnalyses().length > 4) { checkbox.checked = false; error('每份讲义最多选择 4 张图片解析。'); } updateVisualSelectionCount(); };
      label.append(checkbox, document.createTextNode(`${item.label}${item.page_no ? ' · 第' + item.page_no + '页' : ''} · ${item.model} · ${new Date(item.created_at).toLocaleString('zh-CN')}`));
      const details = el('details'); details.append(el('summary', '预览识读结果（需核对）'), el('p', item.content, 'visual-text'));
      container.append(label, details);
    }
  } catch (e) { if(version===visualListVersion)$('visual-evidence-status').textContent=e.message+' 已保留当前选择，可重新刷新。'; }
  if(version===visualListVersion)updateVisualSelectionCount();
}
async function showUploadImages(uploadId) {
  const version = ++uploadImagesVersion;
  const container = $('upload-preview-images');
  container.replaceChildren(window.ui?.skeleton(2, '正在读取插图…') || el('p', '正在读取插图…', 'helper'));
  const data = await api('/api/uploads/' + uploadId + '/images');
  if (version !== uploadImagesVersion) return;
  container.replaceChildren();
  if (!data.images.length) container.append(el('p', data.pending ? '插图还在后台提取，请稍后再打开。' : '未提取到图片。旧资料需重新上传以提取插图。', 'helper'));
  else if (data.pending) container.append(el('p', '插图还在后台提取，已提取的先显示在下面。', 'helper'));
  for (const image of data.images) {
    const card = el('section', undefined, 'visual-card');
    const img = el('img'); img.src = '/api/vision/images/' + image.id; img.alt = image.label; img.loading = 'lazy';
    const button = el('button', '使用视觉模型解析图片', 'secondary'); button.type = 'button';
    const output = el('p', '识读后请核对数值、公式和单位。', 'visual-text');
    button.onclick = async () => {
      button.disabled = true; output.textContent = '视觉模型正在识读，请稍候…';
      try {
        const result = await api('/api/vision/images/' + image.id + '/analyse', {method: 'POST'});
        output.textContent = result.analysis.content + '\n\n解析已保存，可在生成讲义时选择；仍需教师核对。';
        await refreshVisualEvidence();
      } catch (e) { output.textContent = e.message; }
      finally { button.disabled = false; }
    };
    card.append(el('h3', image.label + (image.page_no ? ' · 第' + image.page_no + '页' : '')), img, button, output);
    container.append(card);
  }
}
function invalidateUploadImages() { uploadImagesVersion++; }
function drawVisualEvidence(evidence) {
  if (!evidence || !evidence.length) return;
  const section = el('section', undefined, 'visual-evidence-result');
  section.append(el('h3', '本次使用的图片解析'), el('p', '原图由独立视觉模型识读，语言模型仅使用解析文字。公式、数值及引用支持关系需核对。', 'helper'));
  for (const item of evidence) {
    const details = el('details');
    details.append(el('summary', `[${item.citation_id}] ${item.label} · ${item.model}`));
    const img = el('img'); img.src = '/api/vision/images/' + item.image_id; img.alt = item.label; img.loading = 'lazy';
    details.append(img, el('p', item.content, 'visual-text'), el('p', 'SHA-256: ' + item.normalized_sha256, 'helper'));
    section.append(details);
  }
  $('lecture').append(section);
}
$('refresh-visual-evidence').onclick = refreshVisualEvidence;
refreshVisualEvidence();
