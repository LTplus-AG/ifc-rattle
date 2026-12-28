// Generate complete models from IFC-Lite's own registry and exercise the linked
// executable. The fixtures isolate slot binding, not general EXPRESS validity.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { PINS, checkTable, checkWr11, inputs, parseTable, TARGETS } from '../tools/ifclite_schema.mjs';

const binary = process.argv[2];
assert.ok(binary, 'pass the ifc-bind executable');
for (const pin of PINS) {
  const { ast, registry, table } = await inputs(pin);
  const roles = checkWr11(ast, registry);
  const { entities, slots } = checkTable(ast, registry, table);
  const names = Object.keys(registry.entities).sort((a,b) => a.toUpperCase() < b.toUpperCase() ? -1 : 1);
  const policies = parseTable(table);
  const mode = pin.module === 'ifc4' ? '4' : '3';
  const header = `ISO-10303-21;HEADER;FILE_SCHEMA(('${pin.revision}'));ENDSEC;DATA;\n`;
  function run(op, body) {
    const input = op + mode + '\n' + header + body + 'ENDSEC;END-ISO-10303-21;\n';
    return execFileSync(binary, [], {input, encoding: 'utf8', maxBuffer: 4_000_000});
  }
  let body = '', expected = '';
  for (const [i,name] of names.entries()) {
    const meta = registry.entities[name];
    const {codes} = policies.get(name.toUpperCase());
    const id = names.length - i;
    body += `#${id}=${name}(`;
    expected += `R ${id} ${i} ${codes.length} ${meta.isAbstract ? 2 : 0}`;
    for (const [j,code] of [...codes].entries()) {
      if (j) body += ',';
      const offset = header.length + body.length;
      body += code === '2' ? '*' : '$';
      const verdict = code === '2' || [1,4,6,8].includes(Number(code)) ? 0 : 1;
      expected += ` ${offset} ${offset + 1} ${code.charCodeAt(0)} ${verdict}`;
    }
    body += ');\n';
    expected += '\n';
  }
  const actual = run('', body).split('\n');
  const lines = expected.split('\n');
  assert.equal(actual.length, lines.length);
  lines.forEach((line,i) => assert.equal(actual[i], line, names[i]));

  // Exercise all cardinality classes 0, 1, >1 and every concrete target and owner.
  let owners = '', shapes = '', next = 1000, id = 0;
  expected = '';
  for (const target of TARGETS) {
    for (let n=0; n<27; ++n) {
      const counts = [n%3, Math.floor(n/3)%3, Math.floor(n/9)];
      shapes += `#${++id}=${target}(${registry.entities[target].allAttributes.map(() => '$')});\n`;
      for (const [index,role] of roles.entries()) {
        for (let j=0; j<counts[index]; ++j) {
          const owner = role.sources[(n+j)%role.sources.length];
          const args = registry.entities[owner].allAttributes.map(a =>
            a.name !== role.forward ? '$' : role.aggregate ? `(#${id},#${id})` : `#${id}`);
          owners += `#${next++}=${owner}(${args.join(',')});\n`;
        }
      }
      expected += `W ${id} ${counts.join(' ')} ${counts.filter(c => c===1).length%2}\n`;
    }
  }
  assert.equal(run('W', owners + shapes), expected);
  console.log(`${pin.revision}: linked policies for ${entities} entities, ${slots} slots and ${id} WR11 rows match IFC-Lite.`);
}
