// The socket of one call, in a worker of its own: sound goes straight between the server and the sound card, so nothing the
// page does (drawing, loading, a long list) can make a voice stutter. Everything that isn't sound goes to the page.
let ws, players;

onmessage = ({ data }) => {
  if (!data.url) {                                       // a message for the server; after "hangup" and "bye" the line is closed
    if (data.type !== "bye" && ws.readyState === 1) ws.send(JSON.stringify(data));
    if (data.type === "bye" || data.type === "hangup") ws.close();
    return;
  }
  players = data.players;
  if (data.mic) data.mic.onmessage = ({ data }) => { if (ws.readyState === 1 && ws.bufferedAmount < 32000) ws.send(data); };   // a second behind: skip
  ws = new WebSocket(data.url);
  ws.binaryType = "arraybuffer";
  ws.onopen = () => postMessage({ type: "open" });
  ws.onclose = ({ code }) => { postMessage({ type: "closed", code }); close(); };
  ws.onmessage = ({ data }) => {
    if (typeof data !== "string") {
      if (players.length === 1) return players[0].postMessage(data, [data]);
      const sound = data.slice(1);                       // listening in: the first byte says whose voice it is
      return players[new Uint8Array(data, 0, 1)[0]]?.postMessage(sound, [sound]);
    }
    const event = JSON.parse(data);
    if (event.type === "clear") players[0].postMessage("clear");         // the same way as the sound, so it can't overtake any
    else postMessage(event);
  };
};
