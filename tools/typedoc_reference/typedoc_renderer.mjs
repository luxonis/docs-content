// Copied from luxonis/docs-runtime src/reference/typedoc.mjs (commit 2ad8c2a), which
// renders these references on the live site. This copy only writes the search
// snapshot and heading IDs into the generated pages, so keep symbolSlug in
// step with the runtime: it names the pages that API cross-links point to.
// Framework-neutral TypeDoc reflection rendering, shared by runtime and export tooling.
export const FRONTEND_PACKAGES = ['depthai-viewer-common', 'depthai-pipeline-lib'];
export const FRONTEND_ROOT = '/software-v3/depthai/tools/frontend-libraries';
export const apiPath = (name) => `${FRONTEND_ROOT}/${name}/api-reference/`;
export const symbolSlug = (name) =>
  String(name)
    .replace(/[^a-zA-Z0-9_-]/g, '-')
    .toLowerCase();

export function sortVersions(versions) {
  const parse = (version) =>
    /^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$/.exec(
      version,
    );
  if (
    !Array.isArray(versions) ||
    !versions.length ||
    versions.some(
      (v) =>
        typeof v !== 'string' ||
        !parse(v) ||
        parse(v)[4]
          ?.split('.')
          .some((p) => /^0\d+$/.test(p)),
    )
  ) {
    throw new Error('release.json must contain a nonempty array of semantic versions');
  }
  return [...new Set(versions)].sort((a, b) => {
    const x = parse(a);
    const y = parse(b);
    for (let i = 1; i <= 3; i++)
      if (BigInt(x[i]) !== BigInt(y[i])) return BigInt(x[i]) > BigInt(y[i]) ? -1 : 1;
    if (!x[4] || !y[4]) return x[4] ? 1 : y[4] ? -1 : 0;
    const p = x[4].split('.');
    const q = y[4].split('.');
    for (let i = 0; i < Math.max(p.length, q.length); i++) {
      if (p[i] === q[i]) continue;
      if (p[i] === undefined || q[i] === undefined) return p[i] === undefined ? 1 : -1;
      const pn = /^\d+$/.test(p[i]);
      const qn = /^\d+$/.test(q[i]);
      if (pn && qn) return BigInt(p[i]) > BigInt(q[i]) ? -1 : 1;
      if (pn !== qn) return pn ? 1 : -1;
      return p[i] > q[i] ? -1 : 1;
    }
    return 0;
  });
}

const visible = (node) =>
  !node.flags?.isPrivate &&
  !node.flags?.isProtected &&
  !node.comment?.modifierTags?.includes('@internal');
const typeDeclarations = (type) => {
  if (!type || typeof type !== 'object') return [];
  return [
    ...(type.declaration ? [type.declaration] : []),
    ...[
      type.elementType,
      type.element,
      type.target,
      type.objectType,
      type.indexType,
      type.checkType,
      type.extendsType,
      type.trueType,
      type.falseType,
      type.templateType,
    ].flatMap(typeDeclarations),
    ...(type.types ?? []).flatMap(typeDeclarations),
    ...(type.typeArguments ?? []).flatMap(typeDeclarations),
    ...(type.elements ?? []).flatMap(typeDeclarations),
  ];
};
const typeMembers = (type) => typeDeclarations(type).flatMap((d) => d.children ?? []);
const signaturesOf = (node) => [
  ...(node.signatures ?? []),
  ...(node.indexSignatures ?? []),
  ...[node.getSignature, node.setSignature].filter(Boolean),
  ...typeDeclarations(node.type).flatMap((d) => d.signatures ?? []),
];
const safeUrl = (value) =>
  typeof value === 'string' &&
  /^https?:\/\//.test(value) &&
  !/github\.com\/luxonis\/depthai-web-viewer(?:\/|$)/i.test(value);
const safeText = (value) =>
  String(value ?? '').replace(
    /\[([^\]]+)\]\((?:file:\/\/[^)]+|https?:\/\/github\.com\/luxonis\/depthai-web-viewer[^)]*)\)/g,
    '$1',
  );
const textEscape = (value) => String(value).replace(/[\[\]<>]/g, (c) => `\\${c}`);

export function reflectionIndex(model, packageName, version) {
  if (!model || model.kind !== 1 || !Array.isArray(model.children))
    throw new Error(`Invalid TypeDoc project for ${packageName}`);
  const ids = new Map();
  const names = new Map();
  const visit = (node, name, owner, anchor = name) => {
    if (!visible(node)) return;
    const slug = symbolSlug(owner);
    const href = `${apiPath(packageName)}${slug}/?version=${encodeURIComponent(version)}#api-${symbolSlug(anchor)}`;
    const entry = { node, name, href };
    ids.set(node.id, entry);
    names.set(name, entry);
    if (!names.has(node.name)) names.set(node.name, entry);
    for (const child of [...(node.children ?? []), ...typeMembers(node.type)])
      visit(child, `${name}.${child.name}`, owner);
    for (const signature of signaturesOf(node)) {
      const entry = { node, name, href };
      ids.set(signature.id, entry);
      for (const parameter of [
        ...(signature.parameters ?? []),
        ...(signature.typeParameters ?? []),
      ]) {
        ids.set(parameter.id, entry);
        for (const child of typeMembers(parameter.type))
          visit(child, `${name}.${parameter.name}.${child.name}`, owner);
      }
      for (const child of typeMembers(signature.type))
        visit(child, `${name}.return.${child.name}`, owner);
    }
  };
  for (const child of model.children) visit(child, child.name, child.name);
  return { ids, names };
}

export function renderTypeDoc(
  model,
  { packageName, version, only, index = false, models = {} } = {},
) {
  const local = reflectionIndex(model, packageName, version);
  const peers = Object.entries(models)
    .filter(([name]) => name !== packageName)
    .map(([name, doc]) => reflectionIndex(doc, name, version));
  const resolve = (target) => {
    if (typeof target === 'number') return local.ids.get(target);
    if (typeof target === 'string')
      return local.names.get(target) ?? peers.map((p) => p.names.get(target)).find(Boolean);
    if (target && typeof target === 'object') {
      const name = target.qualifiedName ?? target.name;
      return local.names.get(name) ?? peers.map((p) => p.names.get(name)).find(Boolean);
    }
  };
  const parts = (content) =>
    (content ?? [])
      .map((part) => {
        if (part.kind !== 'inline-tag') return safeText(part.text);
        if (part.tag === '@link' || part.tag === '@linkcode' || part.tag === '@linkplain') {
          const ref = resolve(part.target ?? part.text);
          const rawLabel = part.text || ref?.node.name || 'Reference';
          const label = /^(file:\/\/|\/(?:home|Users|tmp)\/|[A-Za-z]:\\)/.test(rawLabel)
            ? 'Reference'
            : rawLabel;
          if (ref) return `[${textEscape(label)}](${ref.href})`;
          if (safeUrl(part.target)) return `[${textEscape(label)}](${part.target})`;
          return textEscape(
            typeof part.target === 'object' ? part.text || part.target.qualifiedName || '' : label,
          );
        }
        return part.text ?? '';
      })
      .join('')
      .trim();
  if (index) {
    return `${model.children
      .filter(visible)
      .map((node) => {
        const ref = local.ids.get(node.id);
        const summary = parts(node.comment?.summary);
        return `- [${textEscape(node.name)}](${ref.href})${summary ? ` — ${summary.replace(/\n/g, ' ')}` : ''}`;
      })
      .join('\n')}\n`;
  }
  const comments = (node) => {
    const lines = [parts(node.comment?.summary)];
    for (const tag of node.comment?.blockTags ?? []) {
      if (tag.tag === '@privateRemarks') continue;
      const labels = {
        '@remarks': 'Remarks',
        '@example': 'Example',
        '@defaultValue': 'Default',
        '@deprecated': 'Deprecated',
        '@throws': 'Throws',
        '@returns': 'Returns',
        '@see': 'See also',
      };
      lines.push(
        `**${labels[tag.tag] ?? tag.tag.slice(1)}${tag.name ? `: ${tag.name}` : ''}**`,
        parts(tag.content),
      );
    }
    return lines.filter(Boolean).join('\n\n');
  };
  const type = (t, depth = 0) => {
    if (!t) return 'unknown';
    if (depth > 24) return '…';
    const sub = (v) => type(v, depth + 1);
    switch (t.type) {
      case 'intrinsic':
      case 'unknown':
        return t.name ?? 'unknown';
      case 'literal':
        return typeof t.value === 'object' && t.value !== null && 'value' in t.value
          ? `${t.value.negative ? '-' : ''}${t.value.value}n`
          : JSON.stringify(t.value);
      case 'reference':
        return `${t.name ?? resolve(t.target)?.node.name ?? 'unknown'}${t.typeArguments?.length ? `<${t.typeArguments.map(sub).join(', ')}>` : ''}`;
      case 'array':
        return `(${sub(t.elementType)})[]`;
      case 'tuple':
        return `[${(t.elements ?? []).map(sub).join(', ')}]`;
      case 'namedTupleMember':
        return `${t.name}${t.isOptional ? '?' : ''}: ${sub(t.element)}`;
      case 'union':
      case 'intersection':
        return (t.types ?? []).map(sub).join(t.type === 'union' ? ' | ' : ' & ');
      case 'optional':
        return `${sub(t.elementType)}?`;
      case 'rest':
        return `...${sub(t.elementType)}`;
      case 'typeOperator':
        return `${t.operator} ${sub(t.target)}`;
      case 'query':
        return `typeof ${sub(t.queryType)}`;
      case 'indexedAccess':
        return `${sub(t.objectType)}[${sub(t.indexType)}]`;
      case 'conditional':
        return `${sub(t.checkType)} extends ${sub(t.extendsType)} ? ${sub(t.trueType)} : ${sub(t.falseType)}`;
      case 'inferred':
        return `infer ${t.name}${t.constraint ? ` extends ${sub(t.constraint)}` : ''}`;
      case 'mapped':
        return `{ ${t.readonlyModifier ?? ''}${t.readonlyModifier ? 'readonly ' : ''}[${t.parameter} in ${sub(t.parameterType)}${t.nameType ? ` as ${sub(t.nameType)}` : ''}]${t.optionalModifier ?? ''}${t.optionalModifier ? '?' : ''}: ${sub(t.templateType)} }`;
      case 'templateLiteral':
        return `\`${t.head}${(t.tail ?? []).map(([v, suffix]) => `\${${sub(v)}}${suffix}`).join('')}\``;
      case 'predicate':
        return `${t.asserts ? 'asserts ' : ''}${t.name}${t.targetType ? ` is ${sub(t.targetType)}` : ''}`;
      case 'reflection':
        return `{ ${[...(t.declaration?.children ?? []).filter(visible).map((c) => `${c.name}${c.flags?.isOptional ? '?' : ''}: ${sub(c.type)}`), ...(t.declaration?.signatures ?? []).map((s) => signature(s)), ...(t.declaration?.indexSignatures ?? []).map((s) => `[${(s.parameters ?? []).map(parameter).join(', ')}]: ${sub(s.type)}`)].join('; ')} }`;
      default:
        return t.name ?? 'unknown';
    }
  };
  const generics = (node) =>
    node.typeParameters?.length
      ? `<${node.typeParameters.map((p) => `${p.name}${p.type ? ` extends ${type(p.type)}` : ''}${p.default ? ` = ${type(p.default)}` : ''}`).join(', ')}>`
      : '';
  const parameter = (p) =>
    `${p.flags?.isRest ? '...' : ''}${p.name}${p.flags?.isOptional ? '?' : ''}: ${type(p.type)}${p.defaultValue !== undefined ? ` = ${p.defaultValue}` : ''}`;
  const signature = (s) =>
    `${generics(s)}(${(s.parameters ?? []).map(parameter).join(', ')}): ${type(s.type)}`;
  const typeLinks = (node) => {
    const refs = new Map();
    const walk = (t) => {
      if (!t || typeof t !== 'object') return;
      if (t.type === 'reference') {
        const ref = resolve(t.target ?? t.name);
        if (ref) refs.set(ref.href, ref.node.name);
      }
      for (const value of Object.values(t))
        if (Array.isArray(value)) value.forEach(walk);
        else if (value && typeof value === 'object') walk(value);
    };
    walk(node.type);
    for (const t of [...(node.extendedTypes ?? []), ...(node.implementedTypes ?? [])]) walk(t);
    for (const p of node.parameters ?? []) walk(p.type);
    return refs.size
      ? `Types: ${[...refs].map(([href, name]) => `[${textEscape(name)}](${href})`).join(', ')}`
      : '';
  };
  const rendered = new Set();
  const render = (node, name, level = 2) => {
    if (!visible(node) || rendered.has(node.id)) return '';
    rendered.add(node.id);
    const lines = [
      `${'#'.repeat(Math.min(level, 4))} ${textEscape(name)} {% id="api-${symbolSlug(name)}" %}`,
    ];
    const signatures = signaturesOf(node);
    let declaration = node.type
      ? `${node.name}${generics(node)}${node.flags?.isOptional ? '?' : ''}${node.kind === 2097152 ? ' =' : ':'} ${type(node.type)}`
      : `${node.name}${generics(node)}`;
    const keywords = { 128: 'class', 256: 'interface', 2097152: 'type', 8: 'enum' };
    if (keywords[node.kind]) declaration = `${keywords[node.kind]} ${declaration}`;
    if (node.flags?.isReadonly) declaration = `readonly ${declaration}`;
    if (node.flags?.isStatic) declaration = `static ${declaration}`;
    if (node.kind === 4194304) {
      const target = resolve(node.target);
      if (target) lines.push(`See [${textEscape(target.name)}](${target.href}).`);
    }
    if (node.extendedTypes?.length)
      declaration += ` extends ${node.extendedTypes.map((t) => type(t)).join(', ')}`;
    if (node.implementedTypes?.length)
      declaration += ` implements ${node.implementedTypes.map((t) => type(t)).join(', ')}`;
    if (!signatures.length)
      lines.push(
        `\`\`\`typescript\n${declaration}${node.defaultValue !== undefined ? ` = ${node.defaultValue}` : ''}\n\`\`\``,
      );
    lines.push(comments(node), typeLinks(node));
    for (const [i, s] of signatures.entries()) {
      lines.push(
        `**${signatures.length > 1 ? `Overload ${i + 1}` : 'Signature'}**`,
        `\`\`\`typescript\n${node.name}${signature(s)}\n\`\`\``,
        comments(s),
        typeLinks(s),
      );
      for (const p of [...(s.typeParameters ?? []), ...(s.parameters ?? [])]) {
        lines.push(
          `**${s.typeParameters?.includes(p) ? 'Type parameter' : 'Parameter'}: \`${p.name}\`**`,
          `\`\`\`typescript\n${parameter(p)}\n\`\`\``,
          comments(p),
          typeLinks(p),
        );
        for (const child of typeMembers(p.type))
          lines.push(render(child, `${name}.${p.name}.${child.name}`, level + 1));
      }
      for (const child of typeMembers(s.type))
        lines.push(render(child, `${name}.return.${child.name}`, level + 1));
    }
    for (const p of node.typeParameters ?? [])
      lines.push(`**Type parameter: \`${p.name}\`**`, comments(p));
    for (const child of [...(node.children ?? []), ...typeMembers(node.type)])
      lines.push(render(child, `${name}.${child.name}`, level + 1));
    return lines.filter(Boolean).join('\n\n');
  };
  const output = model.children
    .filter((n) => !only || only.includes(n.name))
    .map((n) => render(n, n.name))
    .filter(Boolean)
    .join('\n\n');
  return `${output || 'This export is not available in the selected version.'}\n`;
}
