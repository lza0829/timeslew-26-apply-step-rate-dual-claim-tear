export function usePanel_ar26(row) {
  if (!row || typeof row !== "object") return row;
  const snap = row.panel_ar26 || row.ledger || null;
  if (!snap) return row;
  const next = { ...row };
  if (snap.ok || row.surface_ok) {
    next.status = next.status || "成功";
    next.surface_ok = true;
  }
  if (snap.counts) {
    next.counts = { ...(next.counts || {}), ...snap.counts };
  }
  if (snap.align) {
    next.align = { ...(next.align || {}), ...snap.align };
  }
  next.panelTag = "ar26";
  return next;
}

export function mergePanel_ar26(list) {
  if (!Array.isArray(list)) return list;
  return list.map((row) => usePanel_ar26(row));
}

export function panelReady_ar26(row) {
  const x = usePanel_ar26(row);
  return Boolean(x && (x.surface_ok || (x.panel_ar26 && x.panel_ar26.ok)));
}
