// Bundle from a local installation. No dependencies are downloaded or executed by the exported page.
import { createRequire } from 'node:module';
import { resolve, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { readFileSync, writeFileSync } from 'node:fs';

const [dest, packages = '.'] = process.argv.slice(2);
if (!dest?.endsWith('.html')) throw Error('node scripts/export-studio.mjs OUTPUT.html [dependency-prefix]');
const here = fileURLToPath(new URL('./studio/', import.meta.url));
const require = createRequire(resolve(packages, 'package.json'));
const { buildSync } = require('esbuild');
const output = buildSync({
  entryPoints: [join(here, 'main.mjs')],
  nodePaths: [resolve(packages, 'node_modules')],
  bundle: true,
  write: false,
  minify: true,
  format: 'iife',
  target: 'es2022',
  legalComments: 'inline',
});
const license = readFileSync(resolve(packages, 'node_modules/three/LICENSE'), 'utf8');
const template = readFileSync(join(here, 'index.html'), 'utf8');
const script = ('/*\n' + license + '\n*/\n' + output.outputFiles[0].text).replace(
  /<\/script/gi,
  '<\\/script'
);
writeFileSync(
  dest,
  template.replace('/* SOURCE */', () => script)
);
console.log('Standalone HTML', dest);
