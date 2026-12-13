// Tests for the agent-path -> operator-path mapping in dashboard_v4.html.
//
// The agent runs on the NAS and reports /share/KGAUTOMATION/...; the operator is
// on Windows and sees \\100.114.232.106\KGAUTOMATION\... . These two functions
// are extracted from the real dashboard file (not copied) so the test cannot
// drift from what ships.

const fs = require('fs');
const path = require('path');

const htmlPath = path.join(__dirname, '..', 'dashboard_v4.html');
const html = fs.readFileSync(htmlPath, 'utf8');

function extract(name) {
  const start = html.indexOf(`function ${name}(`);
  if (start < 0) throw new Error(`function ${name} not found in dashboard_v4.html`);
  let depth = 0;
  for (let i = html.indexOf('{', start); i < html.length; i++) {
    if (html[i] === '{') depth++;
    else if (html[i] === '}') {
      depth--;
      if (depth === 0) return html.slice(start, i + 1);
    }
  }
  throw new Error(`unbalanced braces in ${name}`);
}

const code = [extract('normalizeFsPath'), extract('mapAgentPath')].join('\n');
const factory = new Function('state', `${code}\nreturn { normalizeFsPath, mapAgentPath };`);

let failures = 0;
function check(label, got, want) {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  if (ok) {
    console.log(`PASS ${label}: ${JSON.stringify(got)}`);
  } else {
    failures++;
    console.log(`FAIL ${label}: got ${JSON.stringify(got)}, want ${JSON.stringify(want)}`);
  }
}

// ---------- normalizeFsPath ----------
{
  const { normalizeFsPath } = factory({ settings: {} });
  check('posix trimmed', normalizeFsPath('/share/KGAUTOMATION/'), '/share/KGAUTOMATION');
  check('unc to backslashes', normalizeFsPath('//100.114.232.106/KGAUTOMATION/'), '\\\\100.114.232.106\\KGAUTOMATION');
  check('drive to backslashes', normalizeFsPath('C:/Users/patel/KGAUTOMATION/'), 'C:\\Users\\patel\\KGAUTOMATION');
  check('windows-style join on posix', normalizeFsPath('/share/KGAUTOMATION/a\\XML'), '/share/KGAUTOMATION/a/XML');
  check('empty stays empty', normalizeFsPath('   '), '');
}

// ---------- mapping ----------
const AGENT_PATH = '/share/KGAUTOMATION/2627/July/PRINTEN ENTERPRISE/KG2627070283';

{
  const { mapAgentPath } = factory({ settings: {} });
  check('no mapping -> null', mapAgentPath(AGENT_PATH), null);

  const half = factory({ settings: { agentPathPrefix: '/share/KGAUTOMATION' } });
  check('only agent prefix -> null', half.mapAgentPath(AGENT_PATH), null);

  const other = factory({ settings: { openPathPrefix: '\\\\nas\\KGAUTOMATION' } });
  check('only open prefix -> null', other.mapAgentPath(AGENT_PATH), null);
}

{
  const { mapAgentPath } = factory({
    settings: {
      agentPathPrefix: '/share/KGAUTOMATION',
      openPathPrefix: '\\\\100.114.232.106\\KGAUTOMATION',
    },
  });

  check(
    'posix -> unc (full job folder)',
    mapAgentPath(AGENT_PATH),
    '\\\\100.114.232.106\\KGAUTOMATION\\2627\\July\\PRINTEN ENTERPRISE\\KG2627070283',
  );
  check(
    'posix -> unc (xml subfolder)',
    mapAgentPath(AGENT_PATH + '/XML'),
    '\\\\100.114.232.106\\KGAUTOMATION\\2627\\July\\PRINTEN ENTERPRISE\\KG2627070283\\XML',
  );
  check(
    'windows-style join is normalised first',
    mapAgentPath(AGENT_PATH + '\\Artpro Approved'),
    '\\\\100.114.232.106\\KGAUTOMATION\\2627\\July\\PRINTEN ENTERPRISE\\KG2627070283\\Artpro Approved',
  );
  check(
    'prefix alone maps to the target',
    mapAgentPath('/share/KGAUTOMATION'),
    '\\\\100.114.232.106\\KGAUTOMATION',
  );
  check(
    'prefix alone with trailing slash',
    mapAgentPath('/share/KGAUTOMATION/'),
    '\\\\100.114.232.106\\KGAUTOMATION',
  );
  check(
    'case-insensitive prefix match',
    mapAgentPath('/SHARE/kgaUTOMATION/2627/July'),
    '\\\\100.114.232.106\\KGAUTOMATION\\2627\\July',
  );
  check('different share -> null', mapAgentPath('/share/Public/thing'), null);
  check('lookalike prefix -> null', mapAgentPath('/share/KGAUTOMATION2/2627'), null);
  check('shorter than prefix -> null', mapAgentPath('/share'), null);
  check('empty -> null', mapAgentPath(''), null);
}

{
  const { mapAgentPath } = factory({
    settings: { agentPathPrefix: '/mnt/KGAUTOMATION/', openPathPrefix: 'K:\\KGAUTOMATION\\' },
  });
  check(
    'linux mount -> mapped drive',
    mapAgentPath('/mnt/KGAUTOMATION/2627/July/ACME/KG2627070001'),
    'K:\\KGAUTOMATION\\2627\\July\\ACME\\KG2627070001',
  );
}

{
  const { mapAgentPath } = factory({
    settings: { agentPathPrefix: '\\\\100.114.232.106\\KGAUTOMATION', openPathPrefix: '\\\\NAS02\\KGAUTOMATION' },
  });
  check(
    'alias one unc root onto another',
    mapAgentPath('\\\\100.114.232.106\\KGAUTOMATION\\2627\\July\\ACME'),
    '\\\\NAS02\\KGAUTOMATION\\2627\\July\\ACME',
  );
}

{
  // No mapping configured: an already-Windows path must stay exactly as given.
  const { mapAgentPath } = factory({ settings: {} });
  check('unmapped windows path -> null', mapAgentPath('C:\\Users\\patel\\Desktop\\KGAUTOMATION\\a'), null);
}

if (failures) {
  console.log(`\n${failures} FAILURE(S)`);
  process.exit(1);
}
console.log('\nAll path-mapping tests passed');
