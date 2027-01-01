/* Chinese is the canonical UI source. Translate display nodes, never data or form values. */
(() => {
  'use strict';
  const storageKey = 'kantu-language';
  const strings = window.KantuEnglish || {};
  const han = /[\u3400-\u9fff]/;
  const textAttrs = ['aria-label','aria-description','aria-valuetext','title','placeholder','alt','data-label'];
  const ignore = 'script,style,noscript,code,[translate=no],[contenteditable=true]';
  const sources = new WeakMap();
  const clean = text => text.trim().replace(/\s+/g, ' ');
  const get = key => Object.hasOwn(strings, key) ? strings[key] : undefined;
  const prefix = new Map();
  let language = 'zh-CN';
  try { if (localStorage.getItem(storageKey) === 'en') language = 'en'; } catch {}

  // The scanner composes many small fragments around prices, symbols and times.
  // Match the longest known label first. Never use translated text as markup.
  for (const key of Object.keys(strings)) {
    if (!/^[\u3400-\u9fff]/.test(key) || key.includes('{') || key.length > 110) continue;
    if (!prefix.has(key[0])) prefix.set(key[0], []);
    prefix.get(key[0]).push(key);
  }
  for (const bucket of prefix.values()) bucket.sort((a,b) => b.length - a.length);
  const marks = {'，':', ', '。':'. ', '：':': ', '、':', ', '；':'. ', '！':'! ', '？':'? ',
                 '（':' (', '）':') ', '「':'“', '」':'”', '《':'“', '》':'”'};
  const shorthand = (number, unit) => {
    const amount = Number(number) * (unit === '亿' ? 1e8 : 1e4);
    for (const [value, suffix] of [[1e9,'B'],[1e6,'M'],[1e3,'K']]) {
      if (amount >= value) return +(amount/value).toFixed(5) + suffix;
    }
    return +amount.toFixed(4) + '';
  };
  function english(text) {
    if (!han.test(text)) return text;
    const key = clean(text);
    let result = get(key);
    if (result === undefined) {
      const s = key.replace(/(\d+(?:\.\d+)?)\s*([万亿])(?![一-龥]*分之一)/g, (_,n,u) => shorthand(n,u))
        .replace(/周([日一二三四五六])/g, (_,d) => ' ' + ['Sun','Mon','Tue','Wed','Thu','Fri','Sat']['日一二三四五六'.indexOf(d)] + ' ');
      result = format(s);
      if (result == null) result = compose(s);
    }
    return text.slice(0, text.indexOf(text.trim())) + result + text.slice(text.trimEnd().length);
  }

  function format(s) {
    if (/^\d+ 只$/.test(s)) return s.replace(' 只',' stocks');
    if (/^\d+ 晚$/.test(s)) return s.replace(' 晚',' nights');
    if (/^\d+ 张$/.test(s)) return s.replace(' 张',' charts');
    const args = [];
    const template = s.replace(/(?:\d{4}-\d\d-\d\d|\d{1,2}:\d\d(?::\d\d)?|[+−-]?(?:\d+(?:,\d{3})*(?:\.\d+)?%?)|[A-Z]{1,6}(?:\.[A-Z])?(?![a-z]))/g,
      x => '{' + args.push(x) + '}');
    const translated = get(template);
    if (translated == null) return null;
    return translated.replace(/\{(\d+)\}/g, (_,i) => args[i-1]);
  }

  function compose(s) {
    let out = '';
    for (let i=0; i<s.length;) {
      const match = prefix.get(s[i])?.find(k => s.startsWith(k,i) &&
        !(/[a-z0-9]$/i.test(k) && /[a-z0-9]/i.test(s[i+k.length] || '')));
      if (match) {
        const word = get(match);
        if (word) out += ' ' + word + ' ';
        i += match.length;
      } else {
        out += marks[s[i]] ?? s[i];
        i++;
      }
    }
    return out.replace(/\s+/g,' ').replace(/\s+([,.)?!:;%])/g,'$1').replace(/\( /g,'(').trim();
  }

  // Remember the original per node. A fresh tick can update the same node in place.
  function localize(node, field, value, set) {
    const record = sources.get(node);
    const saved = record?.[field];
    if (saved && value === saved.en) {
      if (language !== 'en') set(saved.zh);
      return;
    }
    if (language !== 'en' || !value || !han.test(value)) return;
    const translated = english(value);
    if (translated === value) return;
    const bucket = record || Object.create(null);
    bucket[field] = {zh:value, en:translated};
    if (!record) sources.set(node, bucket);
    set(translated);
  }

  function updateText(node) {
    const parent = node.parentElement;
    if (!parent || parent.tagName === 'TEXTAREA' || parent.closest(ignore)) return;
    // HTML defaults the value of an option to its visible label.
    if (parent.tagName === 'OPTION' && !parent.hasAttribute('value')) parent.setAttribute('value', parent.value);
    localize(node, 'text', node.data, value => { node.data = value; });
  }
  function updateAttrs(el) {
    if (el.closest(ignore)) return;
    for (const name of textAttrs) {
      if (el.hasAttribute(name)) localize(el, name, el.getAttribute(name), v => el.setAttribute(name,v));
    }
  }
  function visit(root) {
    if (root.nodeType === Node.TEXT_NODE) return updateText(root);
    if (root.nodeType !== Node.ELEMENT_NODE || root.closest(ignore)) return;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, {
      acceptNode: node => node.nodeType === Node.ELEMENT_NODE && node.matches(ignore) ?
        NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT
    });
    for (let node=root; node; node=walker.nextNode()) {
      if (node.nodeType === Node.TEXT_NODE) updateText(node);
      else updateAttrs(node);
    }
  }
  const observer = new MutationObserver(records => {
    const added = new Set(), attrs = new Set();
    for (const change of records) {
      if (change.type === 'attributes') attrs.add(change.target);
      else if (change.type === 'characterData') added.add(change.target);
      else for (const node of change.addedNodes) added.add(node);
    }
    for (const node of added) if (node.isConnected && !added.has(node.parentNode)) visit(node);
    for (const el of attrs) if (el.isConnected) updateAttrs(el);
  });
  const buttons = document.querySelectorAll('.langSwitch button');
  function apply(lang, persist) {
    observer.disconnect();
    language = lang === 'en' ? 'en' : 'zh-CN';
    document.documentElement.lang = language;
    if (persist) {
      try { localStorage.setItem(storageKey,language); } catch {}
    }
    for (const btn of buttons) btn.setAttribute('aria-pressed',String(btn.dataset.lang === language));
    visit(document.querySelector('title'));
    visit(document.body);
    if (language === 'en') {
      observer.observe(document.documentElement, {subtree:true, childList:true, characterData:true,
        attributes:true, attributeFilter:textAttrs});
    }
    document.dispatchEvent(new CustomEvent('kantulanguage',{detail:language}));
  }
  window.KantuLang = {
    get en() { return language === 'en'; },
    text: s => language === 'en' ? english(s) : s,
    original: el => [...el.childNodes].map(n => sources.get(n)?.text?.zh ?? n.textContent).join('')
  };
  for (const btn of buttons) btn.addEventListener('click',()=>apply(btn.dataset.lang,true));
  addEventListener('storage', e => {
    if (e.key === storageKey || e.key === null) apply(e.newValue,false);
  });
  document.addEventListener('DOMContentLoaded', () => apply(language,false), {once:true});
})();
