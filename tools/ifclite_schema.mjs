// Cross-check IfcShapeModel.WR11 and the generated Rattle field tables against
// IFC-Lite's EXPRESS AST and schema registry. Read-only; no Rattle Python code.
//
//   node tools/ifclite_schema.mjs [--json]
//
// IFC_LITE selects the checkout (default ~/build-workers/ifc-lite). Its codegen
// and parser packages must already be built: both are imported from dist/.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

export const PINS = [
  { module: 'ifc4', revision: 'IFC4_ADD2_TC1', exp: 'IFC4_ADD2_TC1.exp', registry: 'schema-registry.js',
    sha256: 'e0c50ac913c8617090dda3f7e24203ff0e13b30ec5fe2575941839a6edf3ac1c' },
  { module: 'ifc4x3', revision: 'IFC4X3_DEV_923b0514', exp: 'IFC4X3.exp', registry: 'ifc4x3/schema-registry.js',
    sha256: 'f0e4d923af6e7a8be5490742c11662e48e1fd5dc1bf761f967cb5a62aa458555' },
];

// The reviewed contract, identical in both revisions. `slot` is the zero-based
// physical STEP argument of the source entity that carries the forward reference.
export const ROLES = [
  { role: 'OfProductRepresentation', owner: 'IfcRepresentation', source: 'IfcProductRepresentation',
    forward: 'Representations', slot: 2, bounds: [0, null],
    sources: ['IfcMaterialDefinitionRepresentation', 'IfcProductDefinitionShape'] },
  { role: 'RepresentationMap', owner: 'IfcRepresentation', source: 'IfcRepresentationMap',
    forward: 'MappedRepresentation', slot: 1, bounds: [0, 1], sources: ['IfcRepresentationMap'] },
  { role: 'OfShapeAspect', owner: 'IfcShapeModel', source: 'IfcShapeAspect',
    forward: 'ShapeRepresentations', slot: 0, bounds: [0, 1], sources: ['IfcShapeAspect'] },
];
export const TARGETS = ['IfcShapeRepresentation', 'IfcTopologyRepresentation'];

const liteRoot = () => process.env.IFC_LITE || join(homedir(), 'build-workers', 'ifc-lite');
const load = (path) => import(pathToFileURL(join(liteRoot(), 'packages', path)).href);
const same = (a, b) => a.toUpperCase() === b.toUpperCase();

/** Load one pinned revision: raw EXPRESS, its IFC-Lite AST and registry, Rattle table. */
export async function inputs(pin) {
  const raw = readFileSync(join(liteRoot(), 'packages/codegen/schemas', pin.exp));
  assert.equal(createHash('sha256').update(raw).digest('hex'), pin.sha256, `${pin.exp}: digest`);
  const { parseExpressRules } = await load('codegen/dist/express/declaration-parser.js');
  const { getSchemaRegistry } = await load(`parser/dist/generated/${pin.registry}`);
  const table = readFileSync(new URL(`../bindingcli/src/${pin.module}.rt`, import.meta.url), 'utf8');
  return { ast: parseExpressRules(raw.toString('utf8')), registry: getSchemaRegistry(), table };
}

function index(ast) {
  const entities = new Map(ast.entities.map((e) => [e.name.toUpperCase(), e]));
  const get = (name) => {
    const found = entities.get(name.toUpperCase());
    assert.ok(found, `missing entity ${name}`);
    return found;
  };
  // Root-first chain. IFC entities here use single inheritance.
  const chain = (name) => {
    const entity = get(name);
    assert.ok(entity.supertypes.length <= 1, `${name}: multiple supertypes`);
    return [...(entity.supertypes[0] ? chain(entity.supertypes[0]) : []), entity];
  };
  const isa = (name, parent) => chain(name).some((e) => same(e.name, parent));
  const concrete = (root) => ast.entities.filter((e) => !e.abstract && isa(e.name, root)).map((e) => e.name).sort();
  // Physical slots: explicit attributes root-first; redeclarations reuse a slot.
  const slots = (name) => {
    const out = [];
    for (const entity of chain(name)) {
      for (const a of entity.explicit) {
        if (a.redeclares) {
          const slot = out.find((s) => same(s.name, a.redeclares.attribute));
          assert.ok(slot, `${entity.name}.${a.name}: unknown redeclaration`);
          Object.assign(slot, { optional: a.optional, type: a.type });
        } else out.push({ name: a.name, optional: a.optional, type: a.type, derived: false });
      }
      for (const d of entity.derived) {
        if (!d.redeclares) continue;
        const slot = out.find((s) => same(s.name, d.redeclares.attribute));
        if (slot) slot.derived = true;
      }
    }
    return out;
  };
  return { get, chain, isa, concrete, slots };
}

// SIZEOF(x) = 1, where x is SELF\Owner.Role or a bare Role on IfcShapeModel.
function operand(expr) {
  assert.ok(expr.k === 'binary' && expr.op === '=', 'WR11: expected equality');
  assert.ok(expr.right.k === 'num' && expr.right.value === 1, 'WR11: expected = 1');
  const call = expr.left;
  assert.ok(call.k === 'call' && same(call.name, 'SIZEOF') && call.args.length === 1, 'WR11: expected SIZEOF');
  const arg = call.args[0];
  if (arg.k === 'id') return { role: arg.name, qualifier: null };
  assert.ok(arg.k === 'attr' && arg.base.k === 'group' && arg.base.base.k === 'self', 'WR11: unexpected operand');
  return { role: arg.name, qualifier: arg.base.entity };
}

const xorTerms = (e) => (e.k === 'binary' && e.op === 'XOR' ? [...xorTerms(e.left), ...xorTerms(e.right)] : [e]);

export function checkWr11(ast, registry) {
  const schema = index(ast);
  const rules = schema.get('IfcShapeModel').where.filter((w) => same(w.label, 'WR11'));
  assert.equal(rules.length, 1, 'expected one IfcShapeModel.WR11');
  const { expr } = rules[0];
  // Three-way XOR is parity: it also holds when all three counts are 1.
  assert.ok(expr.k === 'binary' && expr.op === 'XOR' && expr.left.op === 'XOR', 'WR11: expected (a XOR b) XOR c');
  const terms = xorTerms(expr).map(operand);
  assert.deepEqual(terms.map((t) => t.role), ROLES.map((r) => r.role), 'WR11: roles or order');
  assert.deepEqual(schema.concrete('IfcShapeModel'), TARGETS, 'target subtypes');

  const meta = (name) => {
    const found = registry.entities[schema.get(name).name];
    assert.ok(found, `registry: missing ${name}`);
    assert.equal(found.isAbstract, schema.get(name).abstract, `registry: ${name} abstract`);
    assert.equal(found.parent ?? null, schema.get(name).supertypes[0] ?? null, `registry: ${name} parent`);
    return found;
  };
  for (const name of ['IfcShapeModel', ...TARGETS]) meta(name);

  return ROLES.map((want, i) => {
    const owners = schema.chain('IfcShapeModel').filter((e) => e.inverse.some((a) => same(a.name, want.role)));
    assert.deepEqual(owners.map((e) => e.name), [want.owner], `${want.role}: owner`);
    assert.equal(terms[i].qualifier, want.owner === 'IfcShapeModel' ? null : want.owner,
      `${want.role}: qualifier`);
    const inverse = owners[0].inverse.find((a) => same(a.name, want.role));
    assert.equal(inverse.entity, want.source, `${want.role}: source entity`);
    assert.equal(inverse.forAttribute, want.forward, `${want.role}: forward attribute`);
    assert.equal(inverse.aggregate, 'SET', `${want.role}: aggregate`);
    const bound = (x) => (x?.k === 'num' ? x.value : null);
    assert.deepEqual([bound(inverse.low), bound(inverse.high)], want.bounds, `${want.role}: bounds`);
    assert.deepEqual(schema.concrete(want.source), want.sources, `${want.role}: source subtypes`);
    for (const name of new Set([want.source, ...want.sources])) {
      for (const list of [schema.slots(name), meta(name).allAttributes]) {
        assert.equal(list?.findIndex((a) => a.name === want.forward), want.slot, `${name}.${want.forward}: slot`);
      }
    }
    const forward = schema.slots(want.source)[want.slot].type;
    const element = forward.k === 'aggregate' ? forward.of : forward;
    assert.ok(element.k === 'named' && schema.isa('IfcShapeModel', element.name), `${want.forward}: cannot hold a shape`);
    return { role: want.role, owner: want.owner, source: want.source, sources: want.sources,
      forward: want.forward, slot: want.slot, aggregate: forward.k === 'aggregate', bounds: want.bounds };
  });
}

// Check all names (including the two abstract roots) and physical positions
// in the actual lowering. The Rattle proof checks execution against these
// constants. The independent AST check guards changes to the constants.
export function checkLowering(ast, roles, source, spec) {
  const schema = index(ast);
  const family = (root) => ast.entities.filter(e => schema.isa(e.name, root)).map(e => e.name).sort();
  const names = [...roles.flatMap(r => family(r.source)), ...family('IfcShapeModel')].sort();
  const literals = [...source.matchAll(/kinds::same\(key, b"(\w+)"\)/g)].map(m => m[1]).sort();
  assert.deepEqual(literals, names.map(n => n.toUpperCase()).sort(), 'WR11 dispatch names');
  const definitions = [...spec.matchAll(/^(Ifc\w+) = \[ ([0-9, ]+) \]/gm)];
  assert.deepEqual(definitions.map(m => m[1]).sort(), names, 'WR11 contract names');
  for (const [,name,bytes] of definitions) {
    assert.deepEqual(bytes.split(',').map(Number), [...Buffer.from(name.toUpperCase())], name + ': bytes');
  }
  for (const [group,root] of [['Product', roles[0].source], ['Shape', 'IfcShapeModel']]) {
    const row = spec.split('\n').find(line => line.startsWith(group + ' k = '));
    assert.deepEqual([...row.matchAll(/Exact k (Ifc\w+)/g)].map(m => m[1]).sort(), family(root), group);
  }
  roles.forEach(({slot,source:name,aggregate}, i) => {
    assert.equal(aggregate, i !== 1, name + ': aggregate');
    assert.ok(spec.includes(`(c ≡ ${i+1}) × Read bs c ${slot} ids`), name + ': proof slot');
    assert.ok(source.includes(`if code == ${i+1} { return read(args, code, ${slot}); }`), name + ': slot');
  });
}

export function parseTable(text) {
  const rows = new Map();
  for (const [, name, codes, abstract] of text.matchAll(/^\s*add\(out, b"(\w+)", b"(\d*)", (true|false)\);$/gm)) {
    assert.ok(!rows.has(name), `table: duplicate ${name}`);
    rows.set(name, { codes, abstract: abstract === 'true' });
  }
  assert.equal(rows.size, (text.match(/^\s*add\(out,/gm) || []).length, 'table: unparsed rows');
  return rows;
}

/** Arity, abstractness, presence, derived and GlobalId codes. Numeric sign codes are not checked. */
export function checkTable(ast, registry, text) {
  const schema = index(ast);
  const rows = parseTable(text);
  const names = ast.entities.map((e) => e.name.toUpperCase()).sort();
  assert.deepEqual([...rows.keys()], names, 'table: entity set vs AST');
  assert.deepEqual(Object.keys(registry.entities).map((n) => n.toUpperCase()).sort(), names, 'registry: entity set');
  const types = new Map(ast.types.map((t) => [t.name.toUpperCase(), t.spec]));
  const isGlobalId = (spec) => {
    for (let s = spec; s?.k === 'named'; s = types.get(s.name.toUpperCase())) {
      if (same(s.name, 'IfcGloballyUniqueId')) return true;
    }
    return false;
  };
  let slots = 0;
  for (const meta of Object.values(registry.entities)) {
    const row = rows.get(meta.name.toUpperCase());
    const physical = schema.slots(meta.name);
    assert.equal(row.abstract, schema.get(meta.name).abstract, `${meta.name}: abstract vs AST`);
    assert.equal(row.abstract, meta.isAbstract, `${meta.name}: abstract vs registry`);
    assert.equal(row.codes.length, physical.length, `${meta.name}: arity vs AST`);
    assert.deepEqual((meta.allAttributes ?? []).map((a) => a.name), physical.map((s) => s.name),
      `${meta.name}: registry field order`);
    physical.forEach((slot, i) => {
      const code = Number(row.codes[i]);
      const where = `${meta.name}.${slot.name}`;
      assert.ok(code >= 0 && code <= 8, where + ': unknown policy');
      assert.equal(code === 2, slot.derived, `${where}: derived`);
      if (slot.derived) return;
      assert.equal([1, 4, 6, 8].includes(code), slot.optional, `${where}: optional`);
      assert.equal(code === 7 || code === 8, isGlobalId(slot.type), `${where}: GlobalId`);
    });
    slots += physical.length;
  }
  return { entities: rows.size, slots };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const report = {};
  for (const pin of PINS) {
    const { ast, registry, table } = await inputs(pin);
    const roles = checkWr11(ast, registry);
    checkLowering(ast, roles,
      readFileSync(new URL('../sources/src/lib.rt', import.meta.url), 'utf8'),
      readFileSync(new URL('../sources/specs/Lib.antt', import.meta.url), 'utf8'));
    report[pin.revision] = { roles, targets: TARGETS, table: checkTable(ast, registry, table) };
  }
  if (process.argv.includes('--json')) console.log(JSON.stringify(report, null, 2));
  else for (const [revision, r] of Object.entries(report)) {
    console.log(`${revision}: WR11 ${r.roles.length} roles ok; table ${r.table.entities} entities, ${r.table.slots} slots ok`);
  }
}
