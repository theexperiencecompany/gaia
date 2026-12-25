Pod::Spec.new do |s|
  s.name           = 'Mascot'
  s.version        = '1.0.0'
  s.summary        = "Pictures and touch for GAIA's animated character"
  s.description    = s.summary
  s.author         = ''
  s.homepage       = 'https://heygaia.io'
  s.platforms      = { :ios => '16.4' }
  s.source         = { git: '' }
  s.static_framework = true

  s.dependency 'ExpoModulesCore'

  s.pod_target_xcconfig = { 'DEFINES_MODULE' => 'YES' }
  s.source_files = '**/*.swift'
end
