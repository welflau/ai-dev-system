// Native modules listed in the page import map. Historical tests extract named functions
// from this text; the browser and protocol checks execute the actual module graph.
const { readFileSync } = require('node:fs');
const { resolve } = require('node:path');
const root = resolve(__dirname, '../../frontend');
function pageModules() {
    const html = readFileSync(resolve(root, 'index.html'), 'utf8');
    const tag = html.match(/<script type="importmap">([\s\S]*?)<\/script>/);
    if (!tag) throw Error('页面缺少 importmap');
    return Object.keys(JSON.parse(tag[1]).imports).map(key => {
        if (!key.startsWith('/static/') || key.includes('..')) throw Error('模块路径无效: ' + key);
        return key.slice(8);
    });
}
function readModuleSource() {
    return pageModules().map(path => readFileSync(resolve(root, path), 'utf8')).join('\n');
}
function pageStyles() {
    const html = readFileSync(resolve(root, 'index.html'), 'utf8');
    return [...html.matchAll(/<link rel="stylesheet" href="\/static\/(css\/[\w-]+\.css)">/g)].map(hit => hit[1]);
}
function readStyleSource() {
    const links = pageStyles();
    const manifest = readFileSync(resolve(root, 'styles.css'), 'utf8');
    const fallback = [...manifest.matchAll(/@import url\("(css\/[\w-]+\.css)"\);/g)].map(hit => hit[1]);
    if (!links.length || JSON.stringify(fallback) !== JSON.stringify(links)) {
        throw Error('CSS compatibility entry and page have different cascade orders');
    }
    return links.map(path => readFileSync(resolve(root, path), 'utf8')).join('');
}
module.exports = { pageModules, readModuleSource, pageStyles, readStyleSource };
