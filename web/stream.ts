export async function readChat(res: Response, receive: (data: any) => void) {
  if (!res.ok) {
    const err = await res.json().catch(() => null);
    throw Error(err?.detail || err?.error?.message || res.statusText);
  }
  const reader = res.body!.pipeThrough(new TextDecoderStream()).getReader();
  let buf = "";
  outer: while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += value;
    let lines = buf.split("\n");
    buf = lines.pop()!;
    for (const line of lines) {
      if (!line.startsWith("data:")) continue;
      let raw = line.slice(5).trim();
      if (raw === "[DONE]") break outer;
      let data = JSON.parse(raw);
      if (data.error) throw Error(data.error.message || data.error);
      receive(data);
    }
  }
}
