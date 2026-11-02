/** Build a display-only tree. Canonical navigation remains the route/link registry. */
export function buildSidebarNavigation(
  entries,
  canonicalNavigation,
  titles = {},
  localizedNavigation = {},
) {
  const find = (navigation, id) => {
    let children = navigation;
    let node;
    for (const segment of id.split(".")) {
      node = children?.[segment];
      if (!node) return undefined;
      children = node.navigation;
    }
    return node;
  };
  const copySource = (source) => {
    const localized = find(localizedNavigation, source.link.id);
    return {
      ...source,
      link: {
        ...source.link,
        text: localized?.link.text ?? source.link.text,
        path: localized?.link.path ?? source.link.path,
      },
      navigation: Object.fromEntries(
        Object.entries(source.navigation).map(([key, node]) => [key, copySource(node)]),
      ),
    };
  };

  const build = (items, parentId) => {
    if (!Array.isArray(items)) throw new Error(`Sidebar children must be an array: ${parentId}`);
    const result = {};
    for (const [order, item] of items.entries()) {
      const { article, group, title, children, fragment } = item;
      if (Boolean(article) === Boolean(group)) {
        throw new Error("Sidebar entry needs exactly one of article or group");
      }
      if (group && (!Array.isArray(children) || children.length === 0)) {
        throw new Error(`Sidebar group needs children: ${group}`);
      }
      if (fragment && (!article || children?.length)) {
        throw new Error("Sidebar fragments must reference a leaf article");
      }
      const canonical = article ? find(canonicalNavigation, article) : null;
      if (article && !canonical) throw new Error(`Sidebar references unknown article: ${article}`);
      const source = canonical ? copySource(canonical) : null;
      const id = group ? `${parentId}.${group}` : `${article}${fragment ? `#${fragment}` : ""}`;
      if (result[id]) throw new Error(`Duplicate sidebar entry: ${id}`);
      if (!source && !title) throw new Error(`Sidebar group needs a title: ${id}`);
      const navigation = children === undefined ? (source?.navigation ?? {}) : build(children, id);
      const label = title ?? source.link.text;
      result[id] = {
        ...source,
        localId: id,
        link: {
          ...(source?.link ?? {}),
          id: article ?? id,
          path: source ? `${source.link.path}${fragment ? `#${fragment}` : ""}` : "",
          text: titles[label] ?? label,
          order,
          hidden: false,
          exact: true,
        },
        navigation,
        hasPage: source?.hasPage ?? false,
        hasExplicitItemForIndex: source?.hasExplicitItemForIndex ?? false,
        childrenCount: Object.keys(navigation).length,
        siblings: { previous: null, next: null },
      };
    }
    return result;
  };
  return build(entries, "sidebar");
}

export function collectSidebarTitles(configuration) {
  const names = new Set();
  const visit = (entries) => {
    for (const entry of entries) {
      if (entry.title) names.add(entry.title);
      if (entry.children) visit(entry.children);
    }
  };
  for (const entries of Object.values(configuration)) visit(entries);
  return [...names].sort();
}

export function applySidebarConfiguration(navigation, configuration, titles = {}) {
  for (const [root, entries] of Object.entries(configuration)) {
    if (!navigation[root]) throw new Error(`Sidebar references unknown root: ${root}`);
    navigation[root].sidebarNavigation = buildSidebarNavigation(entries, navigation, titles);
  }
}
