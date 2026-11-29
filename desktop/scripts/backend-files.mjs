// Which files of the repository go into resources/backend. Kept apart from stage.mjs so that the
// rule can be checked without building (test/backend-files.test.js).
import fs from 'node:fs';
import path from 'node:path';

// The service reads only these; everything else in the repository stays out of the installer.
const BACKEND = ['server/prompts', 'server/static', 'server/templates', 'assets/ppt-templates', 'tools/ppt-kit/pptkit'];
const BACKEND_FILES = /^(.+\.py|schema\.sql|render_ppt_slides\.ps1)$/;

function copyTree(from, to) {
  for (const entry of fs.readdirSync(from, {withFileTypes: true})) {
    if (entry.name === '__pycache__' || entry.name === '.DS_Store') continue;
    const source = path.join(from, entry.name), target = path.join(to, entry.name);
    if (entry.isDirectory()) copyTree(source, target);
    else { fs.mkdirSync(to, {recursive: true}); fs.copyFileSync(source, target); }
  }
}

// The service folder and its Python packages. Tests never go in, even if they become a package.
function codeFolders(server) {
  return ['', ...fs.readdirSync(server, {withFileTypes: true})
    .filter(entry => entry.isDirectory() && entry.name !== 'tests' && fs.existsSync(path.join(server, entry.name, '__init__.py')))
    .map(entry => entry.name)];
}

export function copyBackend(repo, target) {
  for (const dir of codeFolders(path.join(repo, 'server'))) {
    for (const name of fs.readdirSync(path.join(repo, 'server', dir)).filter(n => BACKEND_FILES.test(n))) {
      fs.mkdirSync(path.join(target, 'server', dir), {recursive: true});
      fs.copyFileSync(path.join(repo, 'server', dir, name), path.join(target, 'server', dir, name));
    }
  }
  for (const dir of BACKEND) copyTree(path.join(repo, dir), path.join(target, dir));
  fs.copyFileSync(path.join(repo, 'LICENSE'), path.join(target, 'LICENSE'));
}
