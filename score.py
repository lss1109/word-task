"""
score.py — 결과 파일(참여자별 CSV)을 모아 응답을 판정하고, 조건별 지표를 계산해 비교합니다.

사용법
  1) Google Drive의 DataPipe 저장 폴더에서 CSV 파일을 모두 내려받아 data/ 폴더에 넣습니다.
  2) 터미널에서:  python score.py data
     (필요한 패키지: pip install pandas scipy)
  3) 결과
     - summary_by_participant.csv : 참여자 1명 = 1행. 조건별 지표와 제외 기준 표시
     - 화면 출력 : 주 분석(대응표본 t검정 3개)과 보조 분석을
                   [제외 기준 적용 전] / [제외 기준 적용 후] 두 번 출력
     summary_by_participant.csv는 jamovi, JASP, SPSS, 엑셀에서 그대로 열 수 있습니다(UTF-8).

판정 규칙 (2차 검사, task == "test" 인 행)
  word_type  응답    판정(test_outcome)
  target     예      hit        (적중)
  target     아니오  miss       (누락)
  lure       예      lure_fa    (유사 미끼 오재인)
  lure       아니오  lure_cr    (정기각)
  new        예      new_fa     (새 단어 오재인, 기준선)
  new        아니오  new_cr     (정기각)
  (응답 없음)        no_response — 비율 계산의 분모에서 뺌

지표 (조건 = self: 자기참조, semantic: 정서 판단)
  hit_self / hit_semantic        = 조건별 본 단어 중 '예' 비율        (분모 최대 8)
  lurefa_self / lurefa_semantic  = 조건별 미끼 중 '예' 비율           (분모 최대 6)
  newfa                          = 새 단어 중 '예' 비율 (조건 없음)    (분모 최대 6)
  enc_rt_self / enc_rt_semantic  = 1차 판단 시간 중앙값(ms, 본 단어, 예·아니오 모두)
    · 반응시간 = 단어가 나타난 순간 ~ 버튼을 누른 순간
    · 4초 제한으로 분포가 잘려 있어 참여자마다 '중앙값'을 씀
    · 4초 안에 답을 바꿀 수 있으므로, rt는 '마지막으로 고른 답'을 누른 시간이고
      처음 고른 답의 시간은 first_rt 열에 따로 있음
    · 200 ms 미만은 단어를 읽기 전에 누른 반응으로 보고 뺌(RT_MIN_MS)

주 분석 (각각 대응표본 t검정: 자기참조 vs 정서 판단)
  1. 적중률            hit_self       vs hit_semantic
  2. 유사 미끼 오재인율  lurefa_self    vs lurefa_semantic   (방향을 정하지 않은 탐색적 가설 → 양측 검정)
  3. 1차 판단 시간      enc_rt_self    vs enc_rt_semantic
  ※ 1차 판단 시간과 1차 '예' 응답은 조건(처치)의 영향을 받는 변수이므로 통제 변인으로 넣지 않음.
     1차 판단 시간은 '두 조건의 처리 난이도가 달랐는지' 보여 주는 종속변인으로만 비교함.
  ※ 단어 정서는 설계에서 이미 맞춰 둠(조건마다 본 단어 긍정 4·부정 4, 미끼 긍정 3·부정 3).

제외 기준 (자동으로 지우지 않고 exclude 열에 표시 → 적용 전/후 결과를 모두 출력)
  1. 자료 사용 비동의 : 디브리핑 후 재동의에서 '비동의' (원래 저장되지 않으므로 보통 0명)
  2. 가설 사전 인지   : 사후 질문 '실험 목적·가설을 미리 들었다'에 '예'
  3. 무응답 과다      : 1차(20개) 또는 2차(34개) 무응답 비율이 MAX_NO_RESPONSE_RATE 초과
  4. 우연 수준 수행   : 전체 적중률(본 단어 16개) - 새 단어 오재인율 <= CHANCE_PR_CUTOFF
                       (본 단어와 새 단어를 구별하지 못함 = '예'를 아무렇게나 누른 수준)
  ※ 테스트 모드 자료(test_mode=True)는 제외 기준과 별개로 항상 분석에서 뺌.
  ※ 절차가 다른 이전 버전 자료(답 바꾸기 기능 이전의 3초 버전 = n_changes 열이 없는 파일)도
     항상 따로 빼고 인원을 알림. exp_version 열(설명문 보강 v10부터 기록)별 인원도 출력함.
  ※ '기억 검사를 예상함', '같은 기기 재참여 의심'은 제외하지 않고 인원만 보고함.
"""
import sys
import glob
import os
import pandas as pd

try:
    from scipy import stats
except ImportError:
    stats = None

# ------------------------- 기준값(필요하면 수정) -------------------------
MAX_NO_RESPONSE_RATE = 0.20   # 무응답 비율이 이보다 크면 '무응답 과다'
CHANCE_PR_CUTOFF = 0.0        # (적중률 - 새 단어 오재인율)이 이 값 이하면 '우연 수준 수행'
RT_MIN_MS = 200               # 이보다 빠른 반응은 반응시간 계산에서 제외


def median_rt(sub):
    """반응시간 중앙값과 사용한 시행 수 (무응답·200 ms 미만 제외)"""
    rts = pd.to_numeric(sub["rt"], errors="coerce").dropna()
    rts = rts[rts >= RT_MIN_MS]
    return (float(rts.median()) if len(rts) else float("nan")), int(len(rts))


def rate(sub, outcome_yes, outcome_no):
    """'예' 판정 수 / (예 + 아니오) — 무응답은 분모에서 제외"""
    yes = (sub["test_outcome"] == outcome_yes).sum()
    no = (sub["test_outcome"] == outcome_no).sum()
    return (yes / (yes + no)) if (yes + no) > 0 else float("nan"), int(yes + no)


def count_changed(sub):
    """답을 바꾼 시행 수 (n_changes 열이 없는 이전 버전 파일이면 0)"""
    if "n_changes" not in sub.columns:
        return 0
    return int((pd.to_numeric(sub["n_changes"], errors="coerce") > 0).sum())


def first_value(df, task, col):
    """해당 task 행의 첫 번째 값(없으면 빈 문자열)"""
    sub = df[df["task"] == task]
    if len(sub) and col in sub.columns:
        v = sub[col].iloc[0]
        return "" if pd.isna(v) else v
    return ""


def score_participant(df):
    """참여자 1명의 자료(여러 행) → 요약 1행"""
    row = {}
    first = df.iloc[0]
    row["participant_id"] = first["participant_id"]
    row["version"] = first["version"]
    row["version_source"] = first["version_source"]
    row["test_mode"] = str(first["test_mode"]).lower() == "true"
    row["exp_version"] = "" if pd.isna(first.get("exp_version", "")) else first.get("exp_version", "")
    # 4초·답 바꾸기 버전부터 n_changes 열이 생김 → 없으면 절차가 다른 이전 버전
    row["old_procedure"] = "n_changes" not in df.columns
    row["prior_attempt_on_device"] = str(first["prior_attempt_on_device"]).lower() == "true"

    enc = df[df["task"] == "encoding"]
    test = df[df["task"] == "test"]

    # --- 2차 검사: 적중률·미끼 오재인율 ---
    for cond in ["self", "semantic"]:
        t = test[(test["word_type"] == "target") & (test["condition"] == cond)]
        l = test[(test["word_type"] == "lure") & (test["condition"] == cond)]
        row[f"hit_{cond}"], row[f"n_target_{cond}"] = rate(t, "hit", "miss")
        row[f"lurefa_{cond}"], row[f"n_lure_{cond}"] = rate(l, "lure_fa", "lure_cr")
        row[f"hit_rt_{cond}"], row[f"n_hit_rt_{cond}"] = median_rt(t[t["test_outcome"] == "hit"])
    n = test[test["word_type"] == "new"]
    row["newfa"], row["n_new"] = rate(n, "new_fa", "new_cr")
    all_targets = test[test["word_type"] == "target"]
    row["hit_all"], _ = rate(all_targets, "hit", "miss")
    row["pr_all"] = row["hit_all"] - row["newfa"]          # 변별 지표(우연 수준 판정에 사용)
    for cond in ["self", "semantic"]:
        row[f"lurefa_minus_newfa_{cond}"] = row[f"lurefa_{cond}"] - row["newfa"]

    # --- 1차 제시: 판단 시간·'예' 비율·무응답 ---
    for cond in ["self", "semantic"]:
        e = enc[(enc["condition"] == cond) & (enc["word_type"] == "target")]
        answered = e[e["response_label"].isin(["예", "아니오"])]
        row[f"enc_rt_{cond}"], row[f"n_enc_rt_{cond}"] = median_rt(answered)
        row[f"enc_yes_rate_{cond}"] = (answered["response_label"] == "예").mean() if len(answered) else float("nan")
        row[f"enc_timeout_{cond}"] = int((e["response_label"] == "무응답").sum())
        # 답을 바꾼 시행 수(참고용)
        row[f"enc_changed_{cond}"] = count_changed(e)

    # --- 무응답, 보존 기간 ---
    row["n_enc"], row["n_test"] = len(enc), len(test)                     # 20개, 34개
    row["enc_no_response"] = int((enc["response_label"] == "무응답").sum())
    row["test_no_response"] = int((test["test_outcome"] == "no_response").sum())
    row["test_changed"] = count_changed(test)
    row["retention_sec"] = round(pd.to_numeric(test["retention_ms"]).dropna().iloc[0] / 1000, 1) \
        if test["retention_ms"].notna().any() else float("nan")

    # --- 사후 질문·재동의 ---
    row["q_device"] = first_value(df, "post_survey", "q_device")
    row["q_expected_memory_test"] = first_value(df, "post_survey", "q_expected_memory_test")
    row["q_heard_hypothesis"] = first_value(df, "post_survey", "q_heard_hypothesis")
    row["reuse_consent"] = first_value(df, "reuse_consent", "response_label")

    # --- 제외 기준 (표시만 함) ---
    reasons = []
    if row["reuse_consent"] != "동의":
        reasons.append("자료사용비동의")
    if row["q_heard_hypothesis"] == "예":
        reasons.append("가설사전인지")
    if (row["enc_no_response"] / max(row["n_enc"], 1) > MAX_NO_RESPONSE_RATE or
            row["test_no_response"] / max(row["n_test"], 1) > MAX_NO_RESPONSE_RATE):
        reasons.append("무응답과다")
    if pd.isna(row["pr_all"]) or row["pr_all"] <= CHANCE_PR_CUTOFF:
        reasons.append("우연수준수행")
    row["exclude_reasons"] = ";".join(reasons)
    row["exclude"] = len(reasons) > 0
    return row


def fmt_p(p):
    return "p < .001" if p < 0.001 else f"p = {p:.3f}"


def paired_test(d, a, b, label, digits=3, unit=""):
    """대응표본 t검정(양측). 두 조건 값이 모두 있는 참여자만 사용."""
    x = d[[a, b]].dropna()
    if len(x) == 0:
        return f"{label}: 두 조건 값이 모두 있는 참여자가 없음"
    diff = x[a] - x[b]
    f = f"{{:.{digits}f}}"
    line = (f"{label}: 자기참조 M = {f.format(x[a].mean())}{unit} (SD = {f.format(x[a].std())}), "
            f"정서 판단 M = {f.format(x[b].mean())}{unit} (SD = {f.format(x[b].std())}), n = {len(x)}")
    # 차이 점수가 모두 같으면(분산 0) t를 계산할 수 없으므로 건너뜀
    if stats is not None and len(x) >= 2 and diff.std() > 1e-9:
        t, p = stats.ttest_rel(x[a], x[b])
        dz = diff.mean() / diff.std()
        line += (f"\n      차이 M = {f.format(diff.mean())}{unit}, "
                 f"t({len(x) - 1}) = {t:.2f}, {fmt_p(p)}, Cohen's dz = {dz:.2f}")
    return line


def report(title, d):
    print(f"\n{'=' * 70}\n{title}  n = {len(d)}  (버전 1: {(d['version'] == 1).sum()}명, "
          f"버전 2: {(d['version'] == 2).sum()}명)\n{'=' * 70}")
    if len(d) == 0:
        return
    print("[주 분석] 대응표본 t검정(양측), 자기참조 vs 정서 판단")
    print(" 1. " + paired_test(d, "hit_self", "hit_semantic", "적중률"))
    print(" 2. " + paired_test(d, "lurefa_self", "lurefa_semantic", "유사 미끼 오재인율"))
    print(" 3. " + paired_test(d, "enc_rt_self", "enc_rt_semantic", "1차 판단 시간(중앙값)", 0, " ms"))

    print("\n[보조 분석·기술 통계]")
    print(f" 새 단어 오재인율(기준선) M = {d['newfa'].mean():.3f} (SD = {d['newfa'].std():.3f})")
    print(" " + paired_test(d, "lurefa_minus_newfa_self", "lurefa_minus_newfa_semantic",
                            "미끼 오재인율 - 새 단어 오재인율"))
    print(" " + paired_test(d, "enc_yes_rate_self", "enc_yes_rate_semantic", "1차 '예' 응답 비율"))
    print(" " + paired_test(d, "enc_timeout_self", "enc_timeout_semantic", "1차 무응답 수(8개 중)", 2, "개"))
    print(" " + paired_test(d, "hit_rt_self", "hit_rt_semantic", "2차 적중 반응시간(중앙값)", 0, " ms"))
    print(" " + paired_test(d, "enc_changed_self", "enc_changed_semantic", "1차에서 답을 바꾼 시행 수(8개 중)", 2, "개"))
    print(f" 2차에서 답을 바꾼 시행 수 M = {d['test_changed'].mean():.2f}개 (34개 중)")
    print(f" 보존 간격(1차 끝 → 2차 시작) M = {d['retention_sec'].mean():.1f}초, "
          f"범위 {d['retention_sec'].min():.1f}~{d['retention_sec'].max():.1f}초")


def main(folder):
    files = sorted(glob.glob(os.path.join(folder, "*.csv")))
    files = [f for f in files if not f.endswith("summary_by_participant.csv")]
    if not files:
        sys.exit(f"{folder} 폴더에 CSV 파일이 없습니다.")
    rows = []
    for f in files:
        df = pd.read_csv(f, encoding="utf-8-sig", dtype={"participant_id": str})
        rows.append(score_participant(df))
    summary = pd.DataFrame(rows)
    out = os.path.join(folder, "summary_by_participant.csv")
    summary.to_csv(out, index=False, encoding="utf-8-sig")
    print(f"파일 {len(summary)}개 → {out} 저장")

    n_test = int(summary["test_mode"].sum())
    n_old = int((summary["old_procedure"] & ~summary["test_mode"]).sum())
    data = summary[~summary["test_mode"] & ~summary["old_procedure"]]
    print(f"테스트 모드 자료 {n_test}개, 절차가 다른 이전 버전 자료 {n_old}개는 분석에서 뺌 "
          f"→ 분석 대상 {len(data)}명")
    if n_old:
        print(summary.loc[summary["old_procedure"] & ~summary["test_mode"], "participant_id"].to_string(index=False))
    vc = data["exp_version"].replace("", "(v10 이전, 같은 절차)").value_counts()
    print("코드 버전별 인원:", vc.to_dict())

    # 제외 기준별 인원 (한 사람이 여러 기준에 해당할 수 있음)
    print("\n제외 기준별 해당 인원:")
    for key in ["자료사용비동의", "가설사전인지", "무응답과다", "우연수준수행"]:
        print(f"  {key}: {data['exclude_reasons'].str.contains(key).sum()}명")
    print(f"  → 하나 이상 해당(제외): {int(data['exclude'].sum())}명")
    if data["exclude"].any():
        print(data.loc[data["exclude"], ["participant_id", "exclude_reasons"]].to_string(index=False))
    print("참고(제외하지 않음): 기억 검사 예상 "
          f"{(data['q_expected_memory_test'] == '예').sum()}명, "
          f"같은 기기 재참여 의심 {int(data['prior_attempt_on_device'].sum())}명, "
          f"스마트폰 외 기기 {((data['q_device'] != '스마트폰') & (data['q_device'] != '')).sum()}명")

    report("[제외 기준 적용 전]", data)
    report("[제외 기준 적용 후]", data[~data["exclude"]])


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "data")
