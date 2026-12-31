export function BriefForm({zh,apply}: {zh:boolean; apply:(text:string)=>void}) {
  const fields = zh ? ["使用者", "改动范围与限制", "验收标准"] : ["Users", "Scope and constraints", "Acceptance criteria"];
  return <form className="mb-mini-popover mb-brief-form" data-testid="brief-form" onSubmit={event=>{
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const lines = fields.flatMap((field,index)=>{
      const value = String(data.get(String(index)) || "").trim();
      return value ? [`- ${field} · ${value}`] : [];
    });
    if (lines.length) apply(lines.join("\n"));
  }}>
    <strong>{zh ? "补齐需求" : "Clarify requirements"}</strong>
    {fields.map((field,index)=><label key={field} className="mb-field">{field}
      <input className="mb-inline-input" name={String(index)} maxLength={800} autoFocus={!index} autoComplete="off"/>
    </label>)}
    <small className="mb-muted">{zh ? "已有信息可跳过，加入草稿后再发送。" : "Skip known details. Review the draft before sending."}</small>
    <button type="submit" className="mb-btn-primary mb-btn-sm">{zh ? "加入草稿" : "Add to draft"}</button>
  </form>;
}
