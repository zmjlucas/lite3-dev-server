import { useSession } from "../session";
export default function Logs() {
  const { logs } = useSession();
  return <div className="panel mono">{logs.length ? [...logs].reverse().map((line, index) =>
    <div className="log" key={index}>{line}</div>) : <span className="muted">No events yet.</span>}</div>;
}
