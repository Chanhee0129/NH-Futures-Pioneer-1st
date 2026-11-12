import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { ReplayDataSchema } from "../data/schema";

export const REPLAY_PATH = resolve(__dirname, "../../public/data/replay.json");

/** 파서가 만든 실제 데이터 파일을 그대로 사용한다 (합성 픽스처 아님). */
export const replay = ReplayDataSchema.parse(JSON.parse(readFileSync(REPLAY_PATH, "utf-8")));
