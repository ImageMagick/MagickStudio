use strict;
use warnings;

our $ContactInfo = 'magick-users@imagemagick.org';
our $Debug = undef;  # no debugging by default
our $DefaultFont = "sans-serif";
our $DocumentDirectory = '';  # relative to server root
our $DocumentRoot = '/var/www/html/MagickStudio';  # server root
our $ExampleImage = 'https://imagemagick.org/image/wizard.jpg';
our $ExpireCache = '+1h';  # when to expire browser cache
our $ExpireThreshold = 8*3600;  # work files time to live
our $HashDigestSalt = '';  # shared-secret for session and work-directory name
our $IconSize = '100x100>';
our $LoadAverageThreshold = 10.0;  # redirect service if load average exceeds threshold
our $MaxFilesize = 8192;  # max file size in kilobytes
our $MaxImageArea = 16384;  # max image area in kilobytes (width*height)
our $MaxImageExtent = 16384;  # max image extent in kilobytes (width*height*frames)
our $MaxWorkFiles = 4096;  # max number of work files
our $MinExpireAge = 7200;  # minimum expire age
our $RedirectURL = "https://warrior.imagemagick.org/scripts/MagickStudio.cgi";
our $SponsorIcon = "networkredux.png";
our $SponsorURL = "http://www.networkredux.com/";
our $Timeout = 120;  # timeout value for uploading an image

#
# Per-IP sliding-window rate limiter across all FastCGI workers.
#
our $RateLimitWindow  = 60;  # seconds
our $RateLimitMaxHits = 30;  # max requests per IP per window
our $RateLimitShareFile = '/dev/shm/magickstudio-ratelimit.mmap';  # shared mmap cache (must be writable by the FastCGI user)
our $RateLimitLockFile = '/dev/shm/magickstudio-ratelimit.lock';  # serializes creation of the share file
our $RateLimitCacheSize = '8m';  # total cache size (~40k active IPs at 8m)
our $RateLimitPageSize = '64k';  # cache page size (each page has its own lock)
our $RateLimitIPv6Prefix = 64;  # IPv6 addresses are limited per prefix (bits, multiple of 8)
1; 
