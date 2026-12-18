# Phone Geopense

Android 사진 메타데이터 동기화 앱과 Home Assistant 수신 통합, 로컬 관리 앱입니다. 기존 Android 패키지 `local.fotoo.geopense` 및 설정을 유지합니다.

## Android
- 최초 권한 허용, HA에서 생성한 연결 코드 붙여넣기, 동기화 조건 선택 후 **저장하고 시작**.
- 사용자가 선택한 조건에서 촬영 시각과 카메라 사진의 GPS 메타데이터만 전송합니다. 사진 원본, 파일명, 현재 위치는 전송하지 않습니다.
- HTTPS와 전용 연결 키를 사용하며, HA가 저장 완료를 응답해야 대기열에서 삭제합니다.
- [APK 릴리스](https://github.com/cleverk2000-code/Phone-geopence/releases): 검증된 기존 인증서로 서명된 APK만 게시합니다. CI의 unsigned artifact는 컴파일 확인 전용입니다.

## Home Assistant
- [HACS 통합](custom_components/fotoo_phone): 이 저장소를 사용자 지정 통합으로 추가합니다. 초기 설치 때만 `configuration.yaml`에 `fotoo_phone: {}`을 추가하고 HA를 재시작합니다. 기존 설치는 기존 구성, DB 및 페어링을 유지하세요.
- [로컬 관리 앱](ha-app/fotoo_geopense): 관리자 Ingress에서 수신 상태, 자동 및 수동 Y700 DB 백업을 관리합니다. 사진 정보와 백업 DB는 HA에 보관됩니다.
- Y700 증분 및 전체 스냅샷 API는 기존 경로와 인증 정책을 유지합니다.

## 빌드 및 서명
`Build and test Phone Geopense` Actions는 공개 표준 runner에서 소스 컴파일 및 테스트를 수행합니다. 원본 서명키를 안전하게 등록하면 수동 실행에서 publish 옵션을 선택하여 기존 인증서로 검증한 뒤 릴리스를 게시할 수 있습니다.

개인 HA URL, 연결 코드, 토큰, keystore, 사진 메타데이터, 백업 DB는 소스나 공개 artifact에 포함하지 마세요. 기존 저장소의 이력·비공개 데이터 브랜치·이전 APK는 복사하지 않았습니다.
