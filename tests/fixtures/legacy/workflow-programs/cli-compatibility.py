async def main(run, request):
    manifest = await run.agent(
        "agent.read", step="inventory", inputs=[request["versions"], request["probe_scope"]],
        task="列出两版公开命令和待执行探测，每项绑定版本、命令与稳定 probe_id。",
        output="manifest",
    )
    facts = await run.map(
        "host.probe", step="probe", items=manifest["probes"], item_key="probe_id",
    )
    delta = await run.agent(
        "agent.read", step="compare", inputs=[manifest, facts],
        task="核对命令覆盖，列出新增、移除或行为变化的命令及其证据引用。",
        output="comparison",
    )
    reviews = []
    if delta["changes"]:
        reviews = await run.map(
            "agent.read", step="review", items=delta["changes"], item_key="change_id",
            task="打开该差异的原始证据，核对影响范围。", output="change_review",
        )
    report = await run.agent(
        "agent.synthesize", step="report", inputs=[manifest, facts, delta, reviews],
        task="生成带证据引用的兼容性报告。", output="compatibility_report",
    )
    verdict = await run.agent(
        "agent.verify", step="verify",
        inputs=[request["versions"], request["probe_scope"], manifest, facts, report],
        task="独立核验枚举覆盖与报告中的结论。", output="verdict",
    )
    return {"report": report, "verdict": verdict}
