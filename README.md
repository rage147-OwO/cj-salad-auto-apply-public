# CJ 프레시밀 샐러드 예약 도우미

CJ 프레시밀의 중식 샐러드 예약 현황을 확인하는 로컬 웹 도구입니다. Python, Playwright Chromium, SQLite를 사용합니다. 비공식 프로젝트이며 CJ와 제휴하지 않습니다.

## 시작하기 (Windows)

Python 3.10 이상과 PowerShell이 필요합니다. 본인에게 이용 권한이 있는 식당의 숫자 ID와 화면에 표시되는 이름을 입력하세요. 아래 값은 예시입니다.

```powershell
$env:SALAD_STORE_ID = '9999'
$env:SALAD_STORE_NAME = '테스트 식당'
.\setup.ps1
.\start.ps1
```

브라우저에서 http://127.0.0.1:8765/ 를 엽니다. 먼저 **로그인 연결**을 눌러 본인 계정으로 로그인하고, **점검**으로 식당·날짜·11시 픽업·0원 상품을 확인하세요. 보안 인증은 브라우저에서 직접 완료해야 합니다. 실제 신청 버튼은 예약을 제출합니다. 사용 전 해당 서비스와 식당의 이용 규정을 확인하세요.

서버는 기본적으로 로컬에서만 열립니다. 브라우저 프로필, 세션, 예약 기록은 `data/`에 저장되므로 공유하지 마세요. 종료는 `.\stop.ps1`입니다.

## 테스트

테스트는 예시 설정과 가짜 응답을 사용하며 실제 신청을 제출하지 않습니다. 브라우저 테스트용 Chromium은 `setup.ps1`이 설치합니다.

```powershell
$env:SALAD_STORE_ID = '9999'
$env:SALAD_STORE_NAME = '테스트 식당'
.\.venv\Scripts\python.exe -m unittest discover -s tests
```
