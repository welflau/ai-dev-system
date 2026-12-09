import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { spawnSync } from 'node:child_process';
import { ESLint } from 'eslint';
import globals from 'globals';
import sources from './sources.cjs';

const root = fileURLToPath(new URL('../../frontend/', import.meta.url));
const modules = sources.pageModules();
const lint = new ESLint({ cwd: root, overrideConfigFile: true, overrideConfig: [{
    files: ['**/*.{js,mjs}'],
    languageOptions: { sourceType: 'module', globals: { ...globals.browser, marked: 'readonly', hljs: 'readonly' } },
    rules: { 'no-undef': 'error', 'no-unused-vars': ['warn', { args: 'none', caughtErrors: 'none' }], 'no-redeclare': 'error' },
}] });
let errors = 0, warnings = 0;
for (const name of modules) {
    const path = fileURLToPath(new URL('../../frontend/' + name, import.meta.url));
    if (spawnSync(process.execPath, ['--check', path], { stdio: 'inherit' }).status !== 0) process.exit(1);
    const [result] = await lint.lintText(readFileSync(path, 'utf8'), {filePath: path});
    errors += result.errorCount;
    warnings += result.warningCount;
    for (const m of result.messages) console.log(`${name}:${m.line}:${m.column} ${m.ruleId}: ${m.message}`);
}
console.log(`${modules.length} ES modules; ${errors} errors, ${warnings} warnings`);
process.exitCode = errors ? 1 : 0;
