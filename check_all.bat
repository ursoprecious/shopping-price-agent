@echo off
rem 예약 작업(ShopPriceCheck, 매일 09:00)이 부르는 파일 - 감시 중인 상품을 모두 확인하고 결과를 data\check.log 에 덧붙입니다.
rem chcp 65001: 한글이 깨지지 않게 UTF-8 로 / cd: 어디서 불러도 이 폴더에서 실행
chcp 65001 >nul
cd /d "%~dp0"
python src\agent.py check >> data\check.log 2>&1
