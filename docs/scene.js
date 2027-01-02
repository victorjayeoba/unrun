// The chart of the page as a thing: the rail is the loss, the ball is the notebook.
// Everything follows from the view that the chart is drawn from too. Sizes are centimetres.
import * as THREE from "./vendor/three.module.min.js";

const ORANGE = "#f37726";
const NIGHT = new THREE.Color("#132636");
const DAY = new THREE.Color("#b9c8d1");
const SECOND = 2.35; // how long a second of training is on the rail
const [BALL, GAP, BLOCK, BASE] = [1.4, 1.7, 6.4, 2.2];
const SEAT = Math.sqrt((BALL + 0.2) ** 2 - (GAP / 2) ** 2);
const FALL = 4.5; // seconds of training that the ball is in the air for
const LIMIT = 10; // as in %unrun loss > 10
// The camera: how far around, how far up, how far away, and the x and y that it looks at.
const VIEWS = {
  wide: {
    night: [0.16, 0.12, 222, 9, 23],
    day: [0.16, 0.12, 222, 2, 23],
    tries: [0.5, 0.3, 212, 10, 24],
  },
  tall: {
    night: [0.95, 0.2, 320, 17, 37],
    day: [0.95, 0.2, 300, 6, 36],
    tries: [1.02, 0.3, 400, 30, 41],
  },
};

const mix = (a, b, part) => a + (b - a) * part;
const between = (x, low, high) => Math.max(low, Math.min(high, x));
const mesh = (geometry, material, at = [0, 0, 0]) => {
  const one = new THREE.Mesh(geometry, material);
  one.position.set(...at);
  one.castShadow = one.receiveShadow = true;
  return one;
};
const group = (...parts) => new THREE.Group().add(...parts);

const steel = new THREE.MeshStandardMaterial({
  color: "#a9adb3",
  metalness: 1,
  roughness: 0.26,
});
const dark = new THREE.MeshStandardMaterial({
  color: "#22323f",
  roughness: 0.42,
});
const glass = new THREE.MeshPhysicalMaterial({
  color: "#f1f9fd",
  transmission: 1,
  roughness: 0,
  ior: 1.5,
  thickness: 0.25,
  emissive: "#22394b", // or it is darker than the night behind it
});
const paint = new THREE.MeshPhysicalMaterial({
  color: ORANGE,
  roughness: 0.5,
  clearcoat: 1,
  clearcoatRoughness: 0.04,
});
const white = new THREE.MeshStandardMaterial({
  color: "#fbf6ec",
  roughness: 0.35,
});

/** A box with round edges: the cells of each side bend around them, all but the middle one. */
function slab(width, height, depth, round) {
  const box = new THREE.BoxGeometry(1, 1, 1, 9, 9, 9);
  const { position, normal } = box.attributes;
  const half = [width, height, depth].map((size) => size / 2 - round);
  for (let i = 0; i < position.count; i++) {
    const at = [position.getX(i), position.getY(i), position.getZ(i)];
    const out = new THREE.Vector3(
      ...at.map((x) => Math.sign(x) * Math.max(0, Math.abs(x) - 1 / 18)),
    ).normalize();
    const edge = at.map((x, k) => Math.sign(x) * half[k]);
    normal.setXYZ(i, ...out);
    position.setXYZ(
      i,
      ...out.multiplyScalar(round).add({
        x: edge[0],
        y: edge[1],
        z: edge[2],
      }),
    );
  }
  return box;
}

function rod(from, to, radius) {
  const [a, b] = [new THREE.Vector3(...from), new THREE.Vector3(...to)];
  const one = mesh(
    new THREE.CapsuleGeometry(radius, a.distanceTo(b), 4, 12),
    steel,
  );
  one.position.copy(a).lerp(b, 0.5);
  one.quaternion.setFromUnitVectors(
    new THREE.Vector3(0, 1, 0),
    b.sub(a).normalize(),
  );
  return one;
}

const cube = slab(BLOCK, BLOCK, BLOCK, 0.6);
const round = new THREE.SphereGeometry(BALL, 64, 40);
const belt = new THREE.SphereGeometry(
  BALL + 0.02,
  64,
  6,
  0,
  Math.PI * 2,
  Math.PI / 2 - 0.15,
  0.3,
).rotateZ(Math.PI / 2);
/** The notebook, with a belt so that it is seen to roll. */
function ball() {
  const one = group(mesh(round, paint), mesh(belt, white));
  one.traverse((part) => (part.receiveShadow = false));
  one.put = ({ x, y, turn }) => {
    one.position.set(x, y, one.position.z);
    one.rotation.z = turn;
  };
  return one;
}

/** Where the ball comes home to. */
function cup(x) {
  const sides = [
    [0.01, 0.4],
    [2.1, 0.4],
    [2.24, 0.5],
    [2.55, 2.3],
    [2.65, 2.4],
    [2.8, 2.4],
    [2.9, 2.3],
    [2.62, 0.1],
    [2.5, 0],
    [0.01, 0],
  ].map(([radius, height]) => new THREE.Vector2(radius, height));
  const metal = steel.clone();
  metal.side = THREE.DoubleSide;
  return mesh(new THREE.LatheGeometry(sides, 64), metal, [x, BASE, 0]);
}

/** What the rail stands on: one machine, with its name on the front. */
function machine(from, to, nameAt) {
  const wide = to - from;
  const paper = Object.assign(document.createElement("canvas"), {
    width: 640,
    height: 64,
  });
  const pen = paper.getContext("2d");
  pen.font = '600 48px Inter, "Helvetica Neue", sans-serif';
  pen.fillStyle = "#eef3f6";
  pen.textBaseline = "middle";
  pen.fillText("virtax machine", 0, 34);
  const print = new THREE.CanvasTexture(paper);
  print.colorSpace = THREE.SRGBColorSpace;
  print.anisotropy = 8;
  const name = new THREE.Mesh(
    new THREE.PlaneGeometry(17, 1.7),
    new THREE.MeshBasicMaterial({ map: print, transparent: true }),
  );
  name.position.set(nameAt + 8.5, BASE / 2, 5.02);
  return group(
    mesh(slab(wide, BASE, 10, 0.25), dark, [from + wide / 2, BASE / 2, 0]),
    name,
  );
}

/**
 * Losses, as [second, loss], as a rail: a tenth of the loss is 9 cm lower. It is smoothed, or no ball could
 * roll on it. Where the loss goes over the limit for good, the rail ends in the air.
 */
function rail(points, { from = 1, home = false, nameAt = -20 } = {}) {
  const last = points.at(-1)[0];
  const good = points.findLastIndex(([, loss]) => loss <= LIMIT);
  const gone = points[good + 1]?.[0] ?? Infinity;
  const height = (second) => {
    if (second >= gone) return 1.1;
    const next = points.findIndex(([at]) => at >= second);
    const [b, high] = points.at(next);
    const [a, low] = points[next - 1] ?? [b, high];
    const part = b > a && next > 0 ? (second - a) / (b - a) : 0;
    return between(mix(Math.log10(low), Math.log10(high), part), -1.45, 1.1);
  };
  const smooth = (second) => {
    let [sum, all] = [0, 0];
    for (let off = -3.4; off <= 3.4; off += 0.1) {
      const weight = Math.exp(-((off / 1.15) ** 2) / 2);
      sum += weight * height(Math.max(points[0][0], second + off));
      all += weight;
    }
    return sum / all;
  };

  const line = [];
  for (let second = from; second <= Math.min(last, gone + 3); second += 0.1) {
    const up = smooth(second);
    if (second > gone - 1.5 && up > -0.05) break;
    line.push(new THREE.Vector3((second - 23) * SECOND, 19.2 + up * 9, 0));
  }
  const end = from + (line.length - 1) * 0.1;
  const path = new THREE.CatmullRomCurve3(line);
  const long = [0];
  for (let i = 1; i < line.length; i++)
    long.push(long[i - 1] + line[i].distanceTo(line[i - 1]));

  const tube = new THREE.TubeGeometry(path, line.length * 2, 0.2, 12);
  const thing = group(
    mesh(tube, steel, [0, 0, GAP / 2]),
    mesh(tube, steel, [0, 0, -GAP / 2]),
  );
  for (let i = 2; i < line.length; i += 7) {
    const { x, y } = line[i];
    const [side, low] = [GAP / 2, y - 0.75];
    thing.add(
      rod([x, y, side], [x, low, side * 0.6], 0.09),
      rod([x, y, -side], [x, low, -side * 0.6], 0.09),
      rod([x, low, side * 0.6], [x, low, -side * 0.6], 0.09),
    );
    if (i % 21 === 2)
      thing.add(
        rod([x, low, 0], [x, BASE, 0], 0.14),
        mesh(new THREE.CylinderGeometry(1, 1, 0.22, 32), steel, [
          x,
          BASE + 0.1,
          0,
        ]),
      );
  }
  const finish = line.at(-1).x;
  thing.add(machine(line[0].x - 4, finish + (home ? 9 : 4), nameAt));
  if (home) thing.add(cup(finish + 4.2));

  const on = (second) => {
    const at = between((second - from) / 0.1, 0, line.length - 1.001);
    const i = Math.floor(at);
    const { x, y } = line[i].clone().lerp(line[i + 1], at - i);
    const way = line[Math.min(line.length - 1, i + 2)]
      .clone()
      .sub(line[Math.max(0, i - 1)])
      .normalize();
    return {
      x: x - way.y * SEAT,
      y: y + way.x * SEAT,
      turn: -mix(long[i], long[i + 1], at - i) / 1.15,
      lean: Math.atan2(way.y, way.x),
    };
  };
  const left = on(end);
  /** Seconds after it left the rail: through the air, and away over the floor. */
  const thrown = (after) => {
    const fly = Math.min(1, after / FALL);
    const roll = Math.max(0, after - FALL) * 1.05;
    return {
      x: left.x + 8 * fly + roll,
      y: mix(left.y, BALL, fly) + 34 * fly * (1 - fly),
      turn: left.turn - (8 * fly + roll) / BALL,
      lean: 0,
    };
  };
  return {
    thing,
    end,
    at: (second) => (second <= end ? on(second) : thrown(second - end)),
    inCup: { x: finish + 4.2, y: BASE + 0.4 + BALL, turn: left.turn - 3 },
    // Where the last step stands that was still good
    line: Math.min(gone, end) - 0.3,
  };
}

/** Lamps that are only seen in the steel and the glass. */
function reflections(renderer) {
  const room = new THREE.Scene();
  room.background = new THREE.Color("#5d6c78");
  for (const [at, size, power] of [
    [[-60, 70, 40], [70, 50], 9],
    [[80, 40, 30], [20, 80], 8],
    [[0, 60, -90], [120, 26], 6],
    [[0, 90, 0], [90, 30], 5],
  ]) {
    const lamp = new THREE.Mesh(
      new THREE.PlaneGeometry(...size),
      new THREE.MeshBasicMaterial({
        color: new THREE.Color(power, power, power),
        side: THREE.DoubleSide,
      }),
    );
    lamp.position.set(...at);
    lamp.lookAt(0, 0, 0);
    room.add(lamp);
  }
  return new THREE.PMREMGenerator(renderer).fromScene(room, 0.02, 1, 500)
    .texture;
}

/**
 * Draws on the canvas when it is told to, and while something is on its way, but not in between.
 * quiet: nothing is on its way, all is there at once. moments and tries: the words that stand in the picture.
 */
export function openScene(canvas, { quiet, moments, tries }) {
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
  renderer.toneMapping = THREE.LinearToneMapping;
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  const world = new THREE.Scene();
  world.environment = reflections(renderer);
  const camera = new THREE.PerspectiveCamera(22, 1, 1, 2000);

  const sun = new THREE.DirectionalLight("#fff", 2.4);
  sun.position.set(-50, 90, 60);
  sun.target.position.set(10, 0, 0);
  sun.castShadow = true;
  sun.shadow.mapSize.set(2048, 2048);
  sun.shadow.radius = 5;
  sun.shadow.bias = -0.0005;
  sun.shadow.normalBias = 0.05;
  Object.assign(sun.shadow.camera, {
    left: -90,
    right: 90,
    top: 60,
    bottom: -60,
    far: 300,
  });
  const floor = new THREE.Mesh(
    new THREE.PlaneGeometry(1600, 1600).rotateX(-Math.PI / 2),
    new THREE.ShadowMaterial(),
  );
  floor.receiveShadow = true;
  // The glass shows what is behind it, and a plain background would not be there.
  const sky = new THREE.Mesh(
    new THREE.SphereGeometry(900, 32, 16),
    new THREE.MeshBasicMaterial({ side: THREE.BackSide }),
  );
  const notebook = ball();
  world.add(sun, sun.target, floor, sky, notebook);

  // What is on its way, and where to. Each goes a part of what is left in every moment.
  const now = { day: 0, tries: 0, rest: 0, home: 0 };
  const goal = { ...now };
  const SPEED = { day: 3, tries: 4, rest: 7, home: 7 };

  const built = new Map();
  /** The rails and blocks of a notebook are made once, when it is first shown. */
  function setOf(view) {
    if (built.has(view)) return built.get(view);
    const broken = rail(view.first);
    const mended =
      view.second.length &&
      rail([...view.first.filter(([at]) => at < view.goal), ...view.second], {
        home: true,
      });
    const blocks = view.snapshots.map((second) => {
      const box = mesh(cube, glass);
      const inside = ball();
      const place = broken.at(second);
      inside.put(place);
      box.position.set(place.x, Math.max(BLOCK / 2, place.y), 0);
      box.rotation.z = place.lean;
      box.receiveShadow = false;
      return { second, thing: group(box, inside), box, inside };
    });
    const set = { broken, mended, blocks };
    set.things = [broken, mended, ...blocks].filter(Boolean);
    for (const { thing } of set.things) world.add(thing);
    built.set(view, set);
    return set;
  }

  let shown, rows, mode;
  const only = (...things) => {
    for (const set of [...built.values(), { things: rows ?? [] }])
      for (const { thing } of set.things)
        thing.visible = things.includes(thing);
  };

  /** One notebook, at the second of it that the chart is at. */
  function show(view) {
    const set = setOf(view);
    const back = view.cut === view.goal && view.cut !== null;
    const mended = back && view.learns;
    const second = mended
      ? view.goal + view.upToAgain
      : (view.cut ?? view.upTo);
    // Found, the ball stands so close to the last block that they are hard to tell apart.
    const until = view.found ? view.cut - 2 : back ? view.cut : view.upTo;
    const kept = set.blocks.filter((each) => each.second <= until);
    shown = { set, view };
    mode = "one";
    only(
      (mended ? set.mended : set.broken).thing,
      ...kept.map(({ thing }) => thing),
    );
    for (const each of set.blocks)
      each.inside.visible = !back || each.second !== view.goal || mended;
    shown.place = (mended ? set.mended : set.broken).at(second);
    notebook.visible = true;
    goal.day = mended || view.found ? 1 : 0;
    goal.tries = 0;
    goal.rest = view.cut === null && view.upTo === view.now ? 1 : 0;
    goal.home = mended && second >= set.mended.end - 0.05 ? 1 : 0;
    if (!mended) now.home = 0;
    wake();
  }

  /** The three fixes side by side, each a list of losses, at a second after they were put in. */
  function showTries(fixes, putIn, second) {
    rows ??= fixes.map((points, i) => {
      const fine = points.at(-1)[1] <= LIMIT;
      const one = rail(points, { from: putIn - 13, home: fine, nameAt: 4 });
      const runner = ball();
      const thing = group(one.thing, runner);
      // The long rail at the back, so that the balls that are thrown off land in sight.
      thing.position.z = fine ? -17 : i * 8.5;
      world.add(thing);
      return { ...one, fine, runner, thing };
    });
    mode = "tries";
    only(...rows.map(({ thing }) => thing));
    notebook.visible = false;
    for (const row of rows) {
      const home = row.fine && second >= row.end;
      // Off the rail it goes twice as fast, or the last one is still in the air at the end.
      const thrown = between(2 * (second - row.end), 0, FALL + 6);
      row.runner.put(
        home ? row.inCup : row.at(Math.min(second, row.end) + thrown),
      );
    }
    goal.day = goal.tries = 1;
    wake();
  }

  const point = new THREE.Vector3();
  /**
   * Puts a word of the page at a place in the scene, or so many pixels above it, inside the picture.
   * Next to another word it goes up until it is clear of that one. Returns where it is.
   */
  function pin(word, [x, y, z], [alongX, alongY], above = 0, next) {
    const { clientWidth: wide, clientHeight: high } = canvas;
    const { offsetWidth, offsetHeight } = word;
    point.set(x, y, z).project(camera);
    const middle = ((point.x + 1) / 2) * wide - offsetWidth * alongX;
    const left = Math.round(between(middle, 8, wide - offsetWidth - 8));
    const foot = ((1 - point.y) / 2) * high + offsetHeight * (1 - alongY);
    const clear = next && left + offsetWidth + 4 > next.left;
    const end = Math.min(foot - above, clear ? next.top - 4 : Infinity);
    const top = Math.round(end - offsetHeight);
    word.style.setProperty("--at", `${left}px ${top}px`);
    word.style.setProperty("--stalk", `${foot - end}px`);
    return { left, top };
  }

  function look() {
    const tall = camera.aspect < 0.9;
    const { night, day, tries } = tall ? VIEWS.tall : VIEWS.wide;
    const [yaw, up, near, x, y] = night.map((each, i) =>
      mix(mix(each, day[i], now.day), tries[i], now.tries),
    );
    const away = tall ? near : near * Math.max(1, 1.5 / camera.aspect);
    camera.position.set(
      x + Math.sin(yaw) * Math.cos(up) * away,
      y + Math.sin(up) * away,
      Math.cos(yaw) * Math.cos(up) * away,
    );
    camera.lookAt(x, y, 0);
    camera.updateMatrixWorld();
    return tall;
  }

  function draw() {
    const tall = look();
    sky.material.color.copy(NIGHT).lerp(DAY, now.day);
    floor.material.opacity = mix(0.55, 0.2, now.day);
    sun.intensity = mix(2.2, 2.6, now.day);
    sun.color.set("#cfe0f5").lerp(new THREE.Color("#fff"), now.day);
    world.environmentIntensity = mix(0.95, 1, now.day);
    glass.emissiveIntensity = 1 - now.day;
    if (mode === "one") {
      const { place, set } = shown;
      const { inCup } = set.mended || { inCup: place };
      notebook.put({
        x: mix(place.x + now.rest * 5.2, inCup.x, now.home),
        y: mix(place.y, inCup.y, now.home),
        turn: mix(place.turn - now.rest * 3.7, inCup.turn, now.home),
      });
      let next;
      for (const [word, second] of moments.toReversed()) {
        if (word.hidden) continue;
        const away = (block) => Math.abs(block.second - second);
        const block = set.blocks.reduce((a, b) => (away(b) < away(a) ? b : a));
        const { x, y } = block.box.position;
        next = pin(word, [x, y + 5, 0], [0.5, 1], 12, next);
      }
    } else
      rows.forEach((row, i) => {
        const z = row.thing.position.z;
        const { x, y } = row.at(tall ? row.end : 0);
        if (tall) pin(tries[i], [x, y + 3, z], [0.5, 1]);
        else pin(tries[i], [x, y, z], [1.1, 0.5]);
      });
    renderer.render(world, camera);
  }

  let waiting = 0;
  let before;
  function wake() {
    before ??= performance.now();
    waiting ||= requestAnimationFrame(frame);
  }
  function frame(time) {
    waiting = 0;
    const passed = Math.max(0, time - before) / 1000;
    before = time;
    let moving = false;
    for (const key in goal) {
      const left = goal[key] - now[key];
      if (quiet || Math.abs(left) < 0.002) now[key] = goal[key];
      else {
        now[key] += left * (1 - Math.exp(-SPEED[key] * passed));
        moving = true;
      }
    }
    draw();
    if (moving) wake();
    else before = undefined;
  }

  function fit() {
    const { clientWidth, clientHeight } = canvas;
    if (!clientWidth) return;
    renderer.setPixelRatio(Math.min(2, devicePixelRatio));
    renderer.setSize(clientWidth, clientHeight, false);
    camera.aspect = clientWidth / clientHeight;
    camera.updateProjectionMatrix();
    if (mode) wake();
  }
  fit();
  new ResizeObserver(fit).observe(canvas);

  return { show, showTries, lineOf: (view) => setOf(view).broken.line };
}
