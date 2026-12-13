const fs = require('fs');
const vm = require('vm');
const html = fs.readFileSync('dashboard_v4.html', 'utf8');
const m = html.match(/<script type="module">([\s\S]*)<\/script>/);
if (!m) { console.log('NO MODULE SCRIPT FOUND'); process.exit(1); }
console.log('script block chars:', m[1].length);
try {
  vm.compileFunction(m[1], [], { filename: 'dashboard_v4-inline.js' });
  console.log('JS syntax OK');
} catch (e) {
  console.log('SYNTAX ERROR:', e.message);
  process.exit(1);
}
