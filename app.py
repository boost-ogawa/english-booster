import streamlit as st
import pandas as pd
import time
from datetime import datetime
from pytz import timezone
import firebase_admin
from firebase_admin import credentials, firestore
import json
import tempfile
import re
import os
import bcrypt
import streamlit.components.v1 as components
import matplotlib.pyplot as plt
from matplotlib import rcParams

# --- 定数設定 ---
GITHUB_DATA_URL = "https://raw.githubusercontent.com/boost-ogawa/english-booster/main/data.csv"
HEADER_IMAGE_URL = "https://github.com/boost-ogawa/english-booster/blob/main/English%20Booster_header.jpg?raw=true"
LEGACY_CSV_URL = "https://raw.githubusercontent.com/boost-ogawa/english-booster/main/user.csv"
# user.csv に手入力した最後の日付。これより後の記録は Firestore から自動反映する
LEGACY_CUTOFF = "2026-06-04"

# --- Firebaseの初期化 ---
firebase_creds_dict = dict(st.secrets["firebase"])
with tempfile.NamedTemporaryFile(mode="w+", delete=False, suffix=".json") as f:
    json.dump(firebase_creds_dict, f)
    f.flush()
    cred = credentials.Certificate(f.name)
    if not firebase_admin._apps:
        firebase_admin.initialize_app(cred)
    os.unlink(f.name)
db = firestore.client()

# --- Firestoreから設定を読み込む関数 ---
def load_config():
    try:
        doc_ref = db.collection("settings").document("app_config")
        doc = doc_ref.get()
        if doc.exists:
            return doc.to_dict()
        else:
            return {}
    except Exception as e:
        print(f"設定の読み込みに失敗しました: {e}")
        return {}

# --- Firestoreに設定を保存する関数 ---
def save_config(fixed_row_index):
    try:
        doc_ref = db.collection("settings").document("app_config")
        doc_ref.set({"fixed_row_index": fixed_row_index})
        print(f"設定を保存しました: fixed_row_index = {fixed_row_index}")
        st.success(f"表示行番号を {fixed_row_index} に保存しました。")
    except Exception as e:
        st.error(f"設定の保存に失敗しました: {e}")

# --- Firestoreに結果を保存する関数 ---
# 戻り値: この教材の初回受験なら True、2回目以降なら False、保存失敗なら None
def save_results(wpm, correct_answers, material_id, nickname):
    jst = timezone('Asia/Tokyo')
    timestamp = datetime.now(jst).isoformat()
    try:
        # 同じ教材の記録がすでにあるか確認（全回数は保存し、初回かどうかを印で残す）
        previous = (db.collection("results")
                      .where("nickname", "==", nickname)
                      .where("material_id", "==", material_id)
                      .limit(1).get())
        is_first = len(previous) == 0
        result_data = {
            "nickname": nickname,
            "timestamp": timestamp,
            "material_id": material_id,
            "wpm": round(wpm, 1),
            "correct_answers": correct_answers,
            "is_first": is_first,
        }
        db.collection("results").add(result_data)
        print(f"結果が保存されました (is_first={is_first})")
        load_wpm_history.clear()  # 過去の結果表・グラフに即反映させる
        user_profile_ref = db.collection("user_profiles").document(nickname)
        user_profile_ref.set({
            "watched_materials": firestore.ArrayUnion([material_id])
        }, merge=True)
        return is_first
    except Exception as e:
        st.error(f"結果の保存に失敗しました: {e}")
        return None

# --- WPM履歴（user.csv の手入力分 + Firestore の各教材の初回記録）を取得する関数 ---
@st.cache_data(ttl=300)
def load_wpm_history(nickname):
    frames = []
    # 1) 手入力時代の記録（user.csv）
    try:
        legacy = pd.read_csv(LEGACY_CSV_URL)
        legacy = legacy[legacy["nickname"] == nickname][["date", "wpm"]].copy()
        legacy["date"] = pd.to_datetime(legacy["date"], errors="coerce")
        frames.append(legacy)
    except Exception as e:
        print(f"user.csv の読み込みに失敗しました: {e}")
    # 2) Firestore の記録から、教材ごとに一番最初の1回だけを採用
    docs = db.collection("results").where("nickname", "==", nickname).stream()
    rows = [d.to_dict() for d in docs]
    if rows:
        fs = pd.DataFrame(rows)
        if "material_id" not in fs.columns:
            fs["material_id"] = None
        fs["ts"] = pd.to_datetime(fs["timestamp"], utc=True, errors="coerce").dt.tz_convert("Asia/Tokyo")
        fs = fs.dropna(subset=["ts"]).sort_values("ts")
        fs = fs.drop_duplicates(subset="material_id", keep="first")
        fs["date"] = fs["ts"].dt.tz_localize(None).dt.normalize()
        fs = fs[fs["date"] > pd.Timestamp(LEGACY_CUTOFF)]
        frames.append(fs[["date", "wpm"]])
    if not frames:
        return pd.DataFrame(columns=["date", "wpm"])
    df = pd.concat(frames).dropna(subset=["date", "wpm"])
    return df.sort_values("date").reset_index(drop=True)

# --- ページ設定（最初に書く必要あり） ---
st.set_page_config(page_title="Speed Reading App", layout="wide", initial_sidebar_state="collapsed")

# --- スタイル設定 ---
st.markdown(
    """
    <style>
    .stApp {
        background-color: #000D36;
        color: #ffffff;
    }
    .custom-paragraph {
        font-family: Georgia, serif;
        line-height: 1.8;
        font-size: 1.5rem;
    }
    div.stButton > button:first-child {
        background-color: #28a745;
        color: white;
        font-weight: bold;
        border-radius: 8px;
        padding: 20px 40px;
        font-size: 1.8rem;
    }
    div.stButton > button:first-child:hover {
        background-color: #218838;
    }
    div[data-testid="stRadio"] label p {
        font-size: 1.2rem !important;
        line-height: 1.4 !important;
        color: #FFFFFF !important;
        margin-bottom: 0.3rem !important;
    }
    /* インタラクティブ教材の起動ボタン（サムネの代わり） */
    div[data-testid="stLinkButton"] a,
    .stLinkButton a {
        display: flex !important;
        flex-direction: column;
        align-items: center;
        justify-content: center;
        gap: 12px;
        width: 100%;
        aspect-ratio: 16 / 9;
        background: linear-gradient(160deg, #123a63 0%, #0b2340 100%);
        border: 1px solid #2a5f8f !important;
        border-radius: 12px;
        color: #ffffff !important;
        text-decoration: none !important;
        box-shadow: 0 8px 24px rgba(0, 0, 0, .35);
        transition: transform .12s, box-shadow .12s, border-color .12s;
    }
    div[data-testid="stLinkButton"] a::before,
    .stLinkButton a::before {
        content: "▶";
        display: flex;
        align-items: center;
        justify-content: center;
        width: 88px;
        height: 88px;
        border-radius: 50%;
        background: #28a745;
        color: #ffffff;
        font-size: 2.2rem;
        padding-left: 8px;
        box-shadow: 0 4px 16px rgba(40, 167, 69, .45);
    }
    div[data-testid="stLinkButton"] a:hover,
    .stLinkButton a:hover {
        transform: translateY(-2px);
        border-color: #28a745 !important;
        box-shadow: 0 12px 30px rgba(0, 0, 0, .45);
    }
    div[data-testid="stLinkButton"] a p {
        font-size: 1.5rem !important;
        font-weight: 700 !important;
        letter-spacing: .04em;
        margin: 0 !important;
    }
    </style>
    """,
    unsafe_allow_html=True
)

# -----------------------------------------------------------
# 画像表示の修正 (iOS互換性を高めるために st.markdown + <img> を使用)
# -----------------------------------------------------------
# st.image(HEADER_IMAGE_URL, use_container_width=True) # <-- この行をコメントアウトまたは削除

st.markdown(
    f"""
    <div style='text-align: center;'>
        <img src='{HEADER_IMAGE_URL}' style='max-width: 100%; height: auto; border-radius: 8px;'>
    </div>
    """,
    unsafe_allow_html=True
)

# --- データ読み込み関数 ---
@st.cache_data(ttl=3600)
def load_material(github_url, row_index):
    try:
        df = pd.read_csv(github_url)
        if 0 <= row_index < len(df):
            material_data = df.iloc[row_index].to_dict()
            material_data['material_id_for_save'] = str(row_index)
            return material_data
        else:
            st.error(f"指定された行番号 ({row_index + 1}) はファイルに存在しません。")
            return None
    except Exception as e:
        st.error(f"GitHubからのデータ読み込みに失敗しました: {e}")
        return None

# --- セッション変数の初期化 ---
if "logged_in" not in st.session_state:
    st.session_state.logged_in = False
if "fixed_row_index" not in st.session_state:
    config = load_config()
    st.session_state.fixed_row_index = config.get("fixed_row_index", 2)
if "page" not in st.session_state:
    st.session_state.page = 0
if "start_time" not in st.session_state:
    st.session_state.start_time = None
if "stop_time" not in st.session_state:
    st.session_state.stop_time = None
if "q1" not in st.session_state:
    st.session_state.q1 = None
if "q2" not in st.session_state:
    st.session_state.q2 = None
if "submitted" not in st.session_state:
    st.session_state.submitted = False
if "nickname" not in st.session_state:
    st.session_state.nickname = ""
if "user_id" not in st.session_state:
    st.session_state.user_id = ""
if "is_admin" not in st.session_state:
    st.session_state.is_admin = False

# --- ページ遷移関数 ---
def go_to_main_page(nickname, user_id, is_admin):
    st.session_state.nickname = nickname.strip()
    st.session_state.user_id = user_id.strip()
    st.session_state.is_admin = is_admin
    st.session_state.logged_in = True
    st.session_state.page = 1
    time.sleep(0.1)
    st.rerun()
# --- YouTube URLを埋め込み形式に正規化する関数 ---
def normalize_youtube_url(url: str) -> str:
    """
    YouTubeの共有リンク（youtu.be/形式）から動画IDを抽出し、
    埋め込み可能なURL形式に変換します。
    """
    
    # 共有リンク（youtu.be/）が含まれているか確認
    if "youtu.be/" in url:
        # スラッシュで分割し、末尾の要素を取得
        video_id_with_params = url.split("/")[-1]
        
        # クエリパラメータ（例: ?t=100）がある場合に、それを削除して純粋な動画IDを抽出
        # クエリパラメータがない場合は、video_id_with_params全体が動画IDになります
        video_id = video_id_with_params.split("?")[0].split("#")[0] 
        
        return f"https://www.youtube.com/embed/{video_id}"
        
    # それ以外の形式、または既に使用可能な埋め込みURLの場合はそのまま返す
    return url

# --- 「スピード測定開始」ボタンが押されたときに実行する関数 ---
def start_reading(page_number):
    st.session_state.start_time = time.time()
    st.session_state.page = page_number

# --- 認証ページ（page 0） ---
if st.session_state.page == 0:
    if st.session_state.logged_in:
        st.session_state.page = 1
        st.rerun()
        st.stop()

    st.title("ニックネームとIDを入力してください")
    col1, _ = st.columns(2)
    with col1:
        nickname = st.text_input("ニックネーム (半角英数字、_、-、半角スペース可)", key="nickname_input", value=st.session_state.get("nickname", ""))
        user_id_input = st.text_input("パスワード（お伝えしているパスワードを入力してください。半角英数字)", type="password", key="user_id_input", value="")
        if st.button("次へ"):
            if not nickname:
                st.warning("ニックネームを入力してください。")
            elif not user_id_input:
                st.warning("IDを入力してください。")
            elif not re.fullmatch(r'[0-9a-zA-Z_\- ]+', nickname):
                st.error("ニックネームは半角英数字、_、-、半角スペースで入力してください。")
            elif not re.fullmatch(r'[0-9a-zA-Z]+', user_id_input):
                st.error("IDは半角英数字で入力してください。")
            else:
                admin_nickname = st.secrets.get("ADMIN_USERNAME")
                admin_hashed_password = st.secrets.get("ADMIN_PASSWORD")
                user_entered_password_bytes = user_id_input.strip().encode('utf-8')
                authenticated = False
                is_admin_user = False
                if nickname.strip() == admin_nickname:
                    if admin_hashed_password and bcrypt.checkpw(user_entered_password_bytes, admin_hashed_password.encode('utf-8')):
                        authenticated = True
                        is_admin_user = True
                if not authenticated:
                    users_from_secrets = st.secrets.get("users", [])
                    for user_info in users_from_secrets:
                        if nickname.strip() == user_info.get("nickname"):
                            stored_hashed_id = user_info.get("user_id")
                            if stored_hashed_id and bcrypt.checkpw(user_entered_password_bytes, stored_hashed_id.encode('utf-8')):
                                authenticated = True
                                is_admin_user = False
                                break
                if authenticated:
                    go_to_main_page(nickname, user_id_input, is_admin_user)
                else:
                    st.error("ニックネームまたはIDが正しくありません。")

# --- 認証後のメインメニューページ（page 1） ---
elif st.session_state.page == 1:
    # -----------------------------------------------------------
    # 1. ヘッダーとログアウトボタンの配置 (3カラムに変更)
    # -----------------------------------------------------------
    col1_header, col2_header, col3_header = st.columns([0.68, 0.12, 0.2])

    with col1_header:
        st.title(f"こんにちは、{st.session_state.nickname}さん！")

    with col2_header:
        # STOPWATCHリンクを中央カラムに配置
        stopwatch_url = "https://english-booster-mlzrmgb7mftcynzupjqkyn.streamlit.app/"
        st.markdown(f"[⏱️STOPWATCH]({stopwatch_url})", unsafe_allow_html=True)
        st.write("(別ウィンドウ)")
    with col3_header:
        # ログアウトボタンを右端カラムに配置
        if st.button("ログアウト"):
            st.session_state.clear()
            st.rerun()
    # -----------------------------------------------------------
    # 2. 管理者設定 (既存のロジックを維持)
    # -----------------------------------------------------------
    if st.session_state.is_admin:
        st.subheader("管理者設定")
        manual_index = st.number_input("表示する行番号 (0から始まる整数)", 0, value=st.session_state.get("fixed_row_index", 0), key="admin_fixed_row_index")
        if st.button("表示行番号を保存", key="save_fixed_row_index"):
            st.session_state.fixed_row_index = manual_index
            save_config(manual_index)
        st.markdown("---")
        st.subheader("ユーザー登録日設定 (管理者のみ)")
        target_nickname = st.text_input("登録日を設定するユーザーのニックネーム", key="target_nickname_input")
        today_jst_date = datetime.now(timezone('Asia/Tokyo')).date()
        selected_enrollment_date = st.date_input("登録日を選択", value=today_jst_date, key="enrollment_date_picker")
        if st.button("登録日を設定", key="set_enrollment_date_button"):
            if target_nickname:
                target_user_profile_ref = db.collection("user_profiles").document(target_nickname)
                enrollment_date_str = selected_enrollment_date.strftime('%Y-%m-%d')
                target_user_profile_ref.set(
                    {"enrollment_date": enrollment_date_str},
                    merge=True
                )
                st.success(f"ユーザー **{target_nickname}** の登録日を **{enrollment_date_str}** に設定しました。")
            else:
                st.warning("登録日を設定するユーザーのニックネームを入力してください。")
    
    # -----------------------------------------------------------
    # 3. 動画と測定結果の統合UI (新しい3カラム構成)
    # -----------------------------------------------------------
    
    # --- ユーザー情報と視聴可能日数の計算 ---
    user_profile_ref = db.collection("user_profiles").document(st.session_state.nickname)
    user_profile_doc = user_profile_ref.get()
    user_profile_data = user_profile_doc.to_dict() if user_profile_doc.exists else {}
    enrollment_date_str = user_profile_data.get("enrollment_date")

    st.markdown("---") # 管理者設定とメインコンテンツの間に区切りを追加

    if enrollment_date_str is None:
        st.info("あなたの動画視聴開始日はまだ設定されていません。管理者に連絡してください。")
    else:
        today_jst = datetime.now(timezone('Asia/Tokyo')).date()
        enrollment_dt = datetime.strptime(enrollment_date_str, '%Y-%m-%d').date()
        days_since_enrollment = (today_jst - enrollment_dt).days + 1
        
        # ★★★ 新しい3カラム定義 ★★★
        # [動画選択リスト(小)] : [動画埋め込み(大)] : [スピード測定/情報(中)]
        col_video_list, col_video_main, col_speed_test = st.columns([0.25, 0.5, 0.25])

        try:
            video_data = pd.read_csv("videos.csv")
            video_data["date"] = pd.to_datetime(video_data["date"])
            
            # 視聴可能な動画のみにフィルタリング
            available_videos = video_data[video_data["release_day"] <= days_since_enrollment] \
                                .sort_values(by="release_day", ascending=False)
            
            if available_videos.empty:
                with col_video_main:
                    st.header("授業動画")
                    st.info("現在、表示できる動画はありません。")
            else:
                # --- 左カラム (動画選択リスト) ---
                with col_video_list:
                    st.header("動画一覧")
                    st.markdown("""
                        <style>
                        /* st.radioの選択肢のテキスト部分（pタグに相当するdiv）のフォントサイズを小さくする */
                        /* サイズは0.85remに設定。必要に応じて0.8remなどに変更してください。 */
                        div[data-testid="stRadio"] label > div > div {
                            font-size: 0.85rem; 
                        }
                        </style>
                    """, unsafe_allow_html=True)
                    
                    # 動画タイトルをリスト化
                    video_options = available_videos["title"].tolist()
                    
                    # ユーザーに動画を選択させる
                    
                    # ★★★ 修正箇所: st.container(height=300) を使用し、ネイティブにスクロールを有効化 ★★★
                    
                    # 1. ラベルをコンテナの外に配置
                    st.write("視聴する動画を選択：") 
                    
                    # 2. 高さ300pxのスクロール可能なコンテナを作成
                    # コンテナ内のコンテンツが溢れた場合、自動的にスクロールバーが表示されます
                    with st.container(height=300):
                        # 3. st.radio をコンテナ内に配置し、ラベルは非表示にする
                        selected_title = st.radio(
                            "動画選択リスト", # ラベル自体は必須だが、非表示にする
                            video_options,
                            key="video_radio",
                            label_visibility="collapsed" # ラベルを非表示
                        )
                    
                    # -----------------------------------------------------------------
                    
                    # 選択された動画のデータ行を取得
                    # st.radio も st.selectbox と同じく選択値を返すため、以下のロジックは変更不要
                    selected_row = available_videos[available_videos["title"] == selected_title].iloc[0]

                # --- 中央カラム (動画埋め込み) ---
                with col_video_main:
                    st.header(selected_row["title"])
                    st.write(selected_row["description"])
                   
                    # URLを準備（YouTubeなら変換、HTMLならそのまま）
                    final_url = normalize_youtube_url(selected_row["url"])

                    # CSVの「type」列によって表示方法を切り替える
                    if selected_row["type"] == "html":
                        # インタラクティブ教材は別タブで開く。
                        # Streamlit の埋め込み枠はサンドボックス付きで、
                        # その中では YouTube プレーヤーが再生を拒否するため。
                        st.link_button("授業映像を再生する", final_url, use_container_width=True)
                        st.caption(
                            "別タブで開きます。映像の途中2か所で自動的に停止し、"
                            "LogicBooster へのリンクが出ます。"
                            "解き終わったら映像のタブに戻って続きを再生してください。"
                        )
                    else:
                        # 従来通りYouTubeなどの場合はst.videoで表示
                        st.video(final_url)
                    # st.write(f"**公開日:** {selected_row['date'].strftime('%Y年%m月%d日')}")

                # --- 右カラム (情報/スピード測定) ---
                with col_speed_test:
                    st.header("スピード測定")
                    st.write("ボタンを押して英文を読みましょう")
                    
                    if st.button("スピード測定開始", key="start_reading_button", use_container_width=True, on_click=start_reading, args=(2,)):
                        pass
                    st.write("　※　文章は毎月更新されます")
                    st.write("　※　測定は何回でもできます")
                    st.write("　※　各月初回の結果が保存されます")

                    st.markdown("---")
                    st.subheader("過去の結果")

                    try:
                        df_user = load_wpm_history(st.session_state.nickname)
                        if not df_user.empty:
                            df_display = df_user.sort_values("date", ascending=False).rename(
                                columns={"date": "測定年月日", "wpm": "WPM"})
                            df_display["測定年月日"] = df_display["測定年月日"].dt.strftime('%Y/%m/%d')
                            st.dataframe(df_display.reset_index(drop=True), hide_index=True)
                        else:
                            st.info("過去の結果データはまだありません。")
                    except Exception as e:
                        st.error(f"結果表表示中にエラーが発生しました: {e}")
                    
                    st.markdown("---")

        except FileNotFoundError:
            st.error("動画情報ファイル (videos.csv) が見つかりません。")
        except Exception as e:
            st.error(f"動画情報の読み込み中にエラーが発生しました: {e}")

    # -----------------------------------------------------------
    # 4. フッター (既存のロジックを維持)
    # -----------------------------------------------------------
    st.markdown("© 2025 英文速解English Booster", unsafe_allow_html=True)

# --- 英文読解ページ（page 2） ---
elif st.session_state.page == 2:
    data = load_material(GITHUB_DATA_URL, st.session_state.fixed_row_index)
    if data is None:
        st.stop()
    st.info("読み終わったらStopボタンを押しましょう")
    col1, _ = st.columns([2, 1])
    with col1:
        st.markdown(
            f"""
            <div class="custom-paragraph">
            {data['main']}
            </div>
            """, unsafe_allow_html=True
        )
    if st.button("Stop"):
        st.session_state.stop_time = time.time()
        st.session_state.page = 3
        st.rerun()

# --- 問題解答ページ（page 3） ---
elif st.session_state.page == 3:
    data = load_material(GITHUB_DATA_URL, st.session_state.fixed_row_index)
    if data is None:
        st.stop()
    st.info("問題を解いてSubmitボタンを押しましょう")
    col1, col2 = st.columns([2, 1])
    with col1:
        st.markdown(f'<div class="custom-paragraph">{data["main"]}</div>', unsafe_allow_html=True)
    with col2:
        st.subheader("Questions")
        q1_choice = st.radio(data["Q1"], [data['Q1A'], data['Q1B'], data['Q1C'], data['Q1D']], key="q1",
                             index=([data['Q1A'], data['Q1B'], data['Q1C'], data['Q1D']].index(st.session_state.q1)
                                    if st.session_state.get('q1') in [data['Q1A'], data['Q1B'], data['Q1C'], data['Q1D']] else None))
        q2_choice = st.radio(data["Q2"], [data['Q2A'], data['Q2B'], data['Q2C'], data['Q2D']], key="q2",
                             index=([data['Q2A'], data['Q2B'], data['Q2C'], data['Q2D']].index(st.session_state.q2)
                                    if st.session_state.get('q2') in [data['Q2A'], data['Q2B'], data['Q2C'], data['Q2D']] else None))
    if st.button("Submit"):
        if st.session_state.q1 is not None and st.session_state.q2 is not None:
            st.session_state.page = 4
            st.rerun()
        else:
            st.error("両方の質問に答えてください。")
# --- 結果表示ページ（page 4） ---
elif st.session_state.page == 4:
    data = load_material(GITHUB_DATA_URL, st.session_state.fixed_row_index)
    if data is None:
        st.stop()

    # --- 先に判定と保存を行う（グラフに今回の結果を反映させるため） ---
    wpm = 0.0
    correct1 = correct2 = False
    has_time = bool(st.session_state.start_time and st.session_state.stop_time)
    if has_time:
        total_time = st.session_state.stop_time - st.session_state.start_time
        word_count = len(data['main'].split())
        wpm = (word_count / total_time) * 60
        correct1 = st.session_state.q1 == data['A1']
        correct2 = st.session_state.q2 == data['A2']
        st.session_state["final_correct1"] = correct1
        st.session_state["final_correct2"] = correct2
        if not st.session_state.submitted:
            material_id_to_save = data.get('material_id_for_save', str(st.session_state.fixed_row_index))
            st.session_state.save_is_first = save_results(
                wpm, int(correct1) + int(correct2), material_id_to_save, st.session_state.nickname)
            st.session_state.submitted = True

    is_first = st.session_state.get("save_is_first")
    if is_first is True:
        st.success("結果を記録しました。この教材の初回記録として、過去の結果に反映されます。")
    elif is_first is False:
        st.info("この教材は2回目以降のため、過去の結果には反映されません（練習として記録だけ残ります）。")

    col1, col2 = st.columns([1, 2])

    # --- 右カラム: WPM推移グラフ ---
    with col2:
        st.subheader(f"{st.session_state.nickname}さんのWPM推移（過去の結果）")
        try:
            df_user = load_wpm_history(st.session_state.nickname)
            if not df_user.empty:
                labels = df_user["date"].dt.strftime('%Y/%m/%d').tolist()
                x = list(range(len(df_user)))
                fig, ax = plt.subplots(figsize=(8, 4))
                ax.plot(x, df_user["wpm"], marker='o', linestyle='-')
                ax.set_ylim(0, 400)
                ax.set_yticks(range(0, 401, 50))
                ax.set_ylabel("WPM")
                ax.set_xlabel("Measurement Date")
                ax.set_xticks(x)
                ax.set_xticklabels(labels, rotation=45)
                plt.grid(axis='y', linestyle='--', alpha=0.7)
                st.pyplot(fig)
            else:
                st.info("WPMデータがまだありません。")
        except Exception as e:
            st.error(f"WPMグラフ描画中にエラーが発生しました: {e}")

    # --- 左カラム: 今回の結果表示 ---
    with col1:
        st.subheader("Result")
        if has_time:
            st.write(f"総単語数: {word_count} 語")
            st.write(f"所要時間: {total_time:.2f} 秒")
            st.write(f"単語数/分: **{wpm:.1f}** WPM")

            st.write(f"Q1: {'✅ 正解' if correct1 else '❌ 不正解'}")
            st.write(f"あなたの解答: {st.session_state.q1}")
            st.write(f"正しい答え: {data['A1']}")

            st.write(f"Q2: {'✅ 正解' if correct2 else '❌ 不正解'}")
            st.write(f"あなたの解答: {st.session_state.q2}")
            st.write(f"正しい答え: {data['A2']}")

        if st.button("意味を確認"):
            st.session_state.page = 5
            st.rerun()


# --- 意味確認ページ（page 5） ---
elif st.session_state.page == 5:
    data = load_material(GITHUB_DATA_URL, st.session_state.fixed_row_index)
    if data is None:
        st.stop()

    st.title("英文と日本語訳")
    col_en, col_ja = st.columns(2)
    with col_en:
        st.subheader("英文")
        st.markdown(
            f"""
            <div class="custom-paragraph">
            {data['main']}
            </div>
            """, unsafe_allow_html=True
        )
    with col_ja:
        st.subheader("日本語訳")
        if 'japanese' in data:
            st.markdown(
                f"""
                <div style="font-family: Georgia, serif; line-height: 1.8; font-size: 1.5rem;">
                {data['japanese']}
                </div>
                """,
                unsafe_allow_html=True
            )
        else:
            st.error("CSVファイルに'japanese'列が存在しません。")
            st.stop()

    if st.button("終了"):
        # 終了時に状態をクリア
        for key in ["page", "start_time", "stop_time", "submitted",
                    "q1", "q2", "final_correct1", "final_correct2", "save_is_first"]:
            st.session_state[key] = None
        st.session_state.page = 1
        st.rerun()
