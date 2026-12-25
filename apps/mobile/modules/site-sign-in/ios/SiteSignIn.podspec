Pod::Spec.new do |s|
  s.name           = 'SiteSignIn'
  s.version        = '1.0.0'
  s.summary        = 'Signs in to a website on the phone and hands back what the site stored'
  s.author         = 'GAIA'
  s.homepage       = 'https://heygaia.io'
  s.platforms      = { :ios => '16.4' }
  s.source         = { git: '' }
  s.static_framework = true
  s.dependency 'ExpoModulesCore'
  s.source_files = '**/*.swift'
end
