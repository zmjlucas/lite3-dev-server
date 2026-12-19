import { useSession } from "../session";

function splitLogLine(line: string): { time: string; message: string } {
  const match = line.match(/^(\d{1,2}:\d{2}:\d{2}(?:\s?[AP]M)?)\s{2,}([\s\S]*)$/i);
  if (match) return { time: match[1], message: match[2] };
  return { time: "", message: line };
}

export default function Logs() {
  const { logs } = useSession();
  if (!logs.length) {
    return <div className="panel logs-panel"><div className="empty">No events yet.</div></div>;
  }
  return <div className="panel logs-panel mono">
    <div className="log-feed">
      {[...logs].reverse().map((line, index) => {
        const { time, message } = splitLogLine(line);
        return <div className="log-row" key={index}>
          <span className="log-time">{time || "—"}</span>
          <span className="log-message">{message}</span>
        </div>;
      })}
    </div>
  </div>;
}
