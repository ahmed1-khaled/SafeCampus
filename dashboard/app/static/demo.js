"use strict";

// All sample records stay in one disposable browser snapshot.
function makeDemo(now) {
  const iso = ms => new Date(ms).toISOString();
  const cameras = [
    ["North Gate", "online", 3], ["Main Library", "online", 6], ["Science Hall", "online", 4],
    ["Student Center", "offline", 2580], ["East Entrance", "online", 5],
    ["Sports Hall", "online", 5], ["South Gate", "stale", 320], ["Arts Building", "online", 2]
  ].map(([name,state,age], i) => ({
    name, state, camera_id:"CAM-0" + (i + 1), last_seen:iso(now - age * 1000)
  }));
  const totals = [2,4,3,6,5,3,4,8,6,5,7,11,8,6,7,4,3,5,9,7,6,12,8,9];
  const urgent = [0,1,0,2,1,1,0,2,1,0,1,4,2,1,2,1,0,1,3,2,1,4,2,3];
  const open = [0,1,0,0,1,0,1,2,0,1,0,2,1,0,1,0,0,2,1,1,0,3,2,4];
  const recent = [
    ["knife",0,"pending","high"], ["suitcase",1,"pending","medium"],
    ["cigarette",2,"confirmed","medium"], ["vape",4,"dismissed","low"],
    ["torn_pants",7,"confirmed","low"], ["suitcase",0,"pending","high"],
    ["cigarette",1,"confirmed","medium"], ["knife",2,"pending","high"],["suitcase",5,"dismissed","medium"]
  ];
  const recentMinutes = [2,5,9,14,19,28,34,46,54];
  const alerts = [];
  let seed = 1452;
  const random = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
  const categories = ["suitcase","cigarette","vape","torn_pants","knife"];
  for (let t=23; t>=0; t--) {
    for (let j=0; j<totals[t]; j++) {
      const n = alerts.length;
      const minutes = t === 23 ? recentMinutes[j] : (23-t)*60 + (j+.55)*60/totals[t];
      const at = now - Math.floor(minutes*60000);
      const r = random();
      let category = categories[r<.356 ? 0 : r<.62 ? 1 : r<.8 ? 2 : r<.92 ? 3 : 4];
      let camera = Math.floor(random()*cameras.length);
      let status = j < open[t] ? "pending" : random() < .63 ? "confirmed" : "dismissed";
      let priority = j < urgent[t] ? "high" : random() < .48 ? "medium" : "low";
      if (category === "knife" && priority !== "high") category = "vape";
      if (priority === "high" && j===0) category = "knife";
      if (t===23) [category, camera, status, priority] = recent[j];
      alerts.push({
        alert_id: "DEMO-" + (5000 - n), camera_id:cameras[camera].camera_id,
        detected_object:category, review_level:priority, status,
        timestamp:iso(at - 2800), received_at:iso(at), event_type:category+"_detected",
        review:status==="pending" ? null : {decision:status, reviewer:"Demo reviewer",reviewed_at:iso(at+70000),note:null}
      });
    }
  }
  return {alerts,cameras,now};
}
