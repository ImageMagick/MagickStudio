#!/usr/bin/perl
#
###############################################################################
#                                                                             #
#                                                                             #
#                                                                             #
#                 M   M   AAA    GGGG  IIIII   CCCC  K   K                    #
#                 MM MM  A   A  G        I    C      K  K                     #
#                 M M M  AAAAA  G GG     I    C      KKK                      #
#                 M   M  A   A  G   G    I    C      K  K                     #
#                 M   M  A   A   GGG   IIIII   CCCC  K   K                    #
#                                                                             #
#                 SSSSS  TTTTT  U   U  DDDD   IIIII   OOO                     #
#                 SS       T    U   U  D   D    I    O   O                    #
#                  SSS     T    U   U  D   D    I    O   O                    #
#                    SS    T    U   U  D   D    I    O   O                    #
#                 SSSSS    T     UUU   DDDD   IIIII   OOO                     #
#                                                                             #
#                                                                             #
#                Image Convert, Edit, and Compose on the Web                  #
#                                                                             #
#                                                                             #
#                           Software Design                                   #
#                             John Cristy                                     #
#                            November 1997                                    #
#                                                                             #
#                                                                             #
#  Copyright (C) 1999 ImageMagick Studio LLC, a non-profit organization       #
#  dedicated to making software imaging solutions freely available.           #
#                                                                             #
#  You may not use this file except in compliance with the License.  You may  #
#  obtain a copy of the License at                                            #
#                                                                             #
#    https://imagemagick.org/license/                                         #
#                                                                             #
#  Unless required by applicable law or agreed to in writing, software        #
#  distributed under the License is distributed on an "AS IS" BASIS,          #
#  WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.   #
#  See the License for the specific language governing permissions and        #
#  limitations under the License.                                             #
#                                                                             #
###############################################################################
#
#  Magick Studio is a Web interface to PerlMagick that can read and write
#  many of the more popular image formats including JPEG, TIFF, PNM, GIF, and
#  Photo CD.  In addition you can interactively resize, rotate, sharpen, color
#  reduce, or add special effects to your image and save the completed work in
#  the same or differing image format.
#
#

use strict;
use warnings;
no warnings qw(uninitialized numeric);

use Cwd qw(abs_path);
use File::Basename qw(dirname);
use lib dirname(abs_path(__FILE__));

use CGI::Fast;
use CGI::Carp;
use Cache::FastMmap;
use Digest::SHA3;
use Encode qw(encode_utf8);
use Fcntl qw(:flock :seek);
use File::Copy qw(copy);
use File::Path qw(rmtree);
use HTTP::Request;
use HTTP::Response;
use Image::Magick;
use JSON::PP qw(encode_json);
use LWP::MediaTypes qw(media_suffix);
use LWP::UserAgent;
use Socket qw(:addrinfo inet_aton inet_ntoa inet_pton unpack_sockaddr_in
  unpack_sockaddr_in6 AF_INET AF_INET6 SOCK_STREAM);
use URI;
use URI::Escape qw(uri_escape uri_unescape);
use URI::URL;
use MagickStudio;

#
# Global variable declarations.
#
my($action, $fetch_count, %Functions, $header, $length, $prefix, $q,
   $request_count, %seen, $timer);
my $LastExpireSweep=0;  # time of the last expiry sweep (throttled to once a minute)
my $NavURL='';  # escaped URL of the current image, set by Header() for Trailer()

our($AllowPrivateURLs, $ContactInfo, $Debug, $DefaultFont, $DocumentDirectory,
    $DocumentRoot, $ExampleImage, $ExpireCache, $ExpireStampFile,
    $ExpireThreshold, $HashDigestSalt, $IconSize, $LoadAverageThreshold,
    $MaxCommentLength, $MaxFetchImages, $MaxFilesize, $MaxImageArea,
    $MaxImageExtent, $MaxRequests, $MaxWorkFiles, $MinExpireAge,
    $RateLimitWindow, $RateLimitMaxHits, $RateLimitShareFile,
    $RateLimitLockFile, $RateLimitCacheSize, $RateLimitPageSize,
    $RateLimitIPv6Prefix, $RequestTimeout, $SponsorIcon, $SponsorURL,
    $Timeout);

#
# Tools a request may select.  ToolType is also part of the session state
# filename, so anything not listed here is discarded.
#
my %ToolTypes=map { $_=>1 } qw(Annotate Colormap Comment Compare Composite
  Decorate Download Draw Effects Enhance FX Identify Resize Transform Upload
  View);

#
# File upload fields; their values are client-side filenames.
#
my %UploadFields=map { $_=>1 } qw(File CompareFile CompositeFile);

#
# Formats the upload form may prefix to an uploaded image or a Meta string.
#
my @UploadTypes=
(
  'Implicit',
  'caption',
  'cmyk',
  'fax',
  'gradient',
  'granite',
  'gray',
  'hald',
  'label',
  'mono',
  'netscape',
  'pango',
  'pattern',
  'plasma',
  'rgb',
  'rgba',
  'text',
  'uyvy',
  'xc',
  'yuv'
);

#
# Upload formats that generate an image from the Meta string alone.  The raw
# formats (rgb, gray, ...) are not listed: without an uploaded file they would
# read an arbitrary server-side path.
#
my %MetaTypes=map { $_=>1 } qw(caption gradient granite hald label netscape
  pango pattern plasma text xc);

#
# Coders a visitor may never write: they execute scripts, reach the network
# or the display, write outside the work area, or emit HTML into a directory
# the web server publishes.
#
my %UnsafeFormats=map { $_=>1 } qw(clipboard ephemeral fd file ftp htm html
  http https inline mpr mpri msl print scan scanx screenshot shtml show tmp
  url vid win x);

#
# Change these variables to reflect your environment.
#
#$ENV{'ftp_proxy'}='http://webproxy.imagemagick.org/';
#$ENV{'http_proxy'}='http://webproxy.imagemagick.org/';
$ENV{LD_LIBRARY_PATH}='/usr/local/lib:/usr/lib64:/usr/lib';
$ENV{MAGICK_FONT_PATH}=$DocumentRoot . $DocumentDirectory . "/fonts";
$ENV{PATH}='/bin:/usr/bin:/usr/openwin/bin:/usr/local/bin';
$ENV{TMPDIR}=$DocumentRoot . $DocumentDirectory . "/tmp";

###############################################################################
#  Shared helpers: request parameters, validation, tokens, and remote fetch.  #
###############################################################################

#
# Return a request parameter in scalar context.  CGI::param() in list context
# returns every value of a repeated parameter, which lets a visitor inject
# extra named arguments into any method call it is interpolated into.
#
sub Param
{
  my($name) = @_;

  return(scalar $q->param($name));
}

#
# Escape text for inclusion in HTML content or an attribute value.
#
sub EscapeHTML
{
  my($text) = @_;

  $text=defined($text) ? "$text" : '';
  $text=~s/&/&amp;/g;
  $text=~s/</&lt;/g;
  $text=~s/>/&gt;/g;
  $text=~s/"/&quot;/g;
  $text=~s/'/&#39;/g;
  return($text);
}

###############################################################################
#  Interface helpers: buttons, color fields, option grids, parameter hints.   #
###############################################################################

#
# Button labels.  A button still submits the action name the request loop
# dispatches on; only the text a visitor reads is friendlier.
#
my %ActionLabels=
(
  'annotate'=>'Annotate',
  'compare'=>'Compare',
  'composite'=>'Composite',
  'decorate'=>'Decorate',
  'draw'=>'Draw',
  'effect'=>'Apply Effect',
  'enhance'=>'Enhance',
  'output'=>'Convert',
  'quantize'=>'Apply Colormap',
  'resize'=>'Resize',
  'send'=>'Send Feedback',
  'transform'=>'Transform',
  'upload'=>'Upload to FTP Server',
  'view'=>'View Image'
);

#
# Option names that read better with their own capitalization.
#
my %ChoiceLabels=
(
  'channel F(x)'=>'Channel F(x)',
  'clahe'=>'CLAHE',
  'clipboard as CLUT'=>'Clipboard as CLUT',
  'clut'=>'CLUT',
  'forward Fourier transform'=>'Forward Fourier transform',
  'hald-clut'=>'Hald CLUT',
  'inverse Fourier transform'=>'Inverse Fourier transform'
);

#
# What the free-form parameter means for each option, and a value to try.
#
my %EffectHints=
(
  'adaptive blur *'=>['Radius x sigma.','0x2'],
  'adaptive sharpen *'=>['Radius x sigma.','0x2'],
  'adaptive threshold *'=>['Width x height of the local neighborhood.','15x15'],
  'bilateral blur *'=>['Width x height of the neighborhood.','8x8'],
  'black threshold *'=>['Pixels darker than this threshold become black.','20%'],
  'blur *'=>['Radius x sigma. A radius of 0 picks one to suit the sigma.','0x2'],
  'canny edge *'=>['Radius x sigma + lower% + upper%.','0x1+10%+30%'],
  'edge detect *'=>['Radius in pixels.','1'],
  'emboss *'=>['Radius x sigma.','0x1'],
  'gaussian blur *'=>['Radius x sigma.','0x2'],
  'gray shade *'=>['Light source azimuth x elevation, in degrees.','30x30'],
  'guided filter *'=>['Radius x epsilon, optionally x subsampling. Larger epsilon smooths more.','8x0.01'],
  'hough line *'=>['Width x height + threshold.','9x9+40'],
  'kuwahara *'=>['Radius in pixels.','2'],
  'mean shift *'=>['Width x height + color distance.','7x7+10%'],
  'median filter *'=>['Width x height of the neighborhood.','3x3'],
  'mode *'=>['Width x height of the neighborhood.','3x3'],
  'motion blur *'=>['Radius x sigma + angle in degrees.','0x8+45'],
  'range threshold *'=>['Low black, low white, high white, high black.','10%,20%,80%,90%'],
  'reduce noise *'=>['Width x height of the neighborhood.','3x3'],
  'rotational blur *'=>['Angle in degrees.','10'],
  'selective blur *'=>['Radius x sigma + contrast threshold.','0x4+10%'],
  'shade *'=>['Light source azimuth x elevation, in degrees.','30x30'],
  'sharpen *'=>['Radius x sigma.','0x1'],
  'spread *'=>['Distance in pixels.','3'],
  'threshold *'=>['Pixels brighter than this threshold become white, the rest black.','50%'],
  'unsharp mask *'=>['Radius x sigma + gain + threshold.','0x1+1.0+0.05'],
  'white threshold *'=>['Pixels brighter than this threshold become white.','80%']
);

my %FXHints=
(
  'channel F(x) *'=>['A channel expression, for example to exchange two channels.','red<=>blue'],
  'charcoal drawing *'=>['Radius x sigma.','0x1'],
  'color-matrix *'=>['Matrix values, row by row, separated by spaces or commas.','0.393 0.769 0.189 0.349 0.686 0.168 0.272 0.534 0.131'],
  'connected components *'=>['Connectivity: 4 or 8.','4'],
  'convolve *'=>['Kernel values, row by row, for a square kernel.','0,-1,0,-1,5,-1,0,-1,0'],
  'distort *'=>['Arguments for the Distort Type chosen below.','60'],
  'evaluate *'=>['Value for the Evaluate Type chosen below.','3'],
  'function *'=>['Parameters for the Function Type chosen below.','3,-90'],
  'F(x) *'=>['An F(x) expression applied to every pixel.','(r+g+b)/3'],
  'implode *'=>['Amount. Negative values explode instead.','0.5'],
  'morph *'=>['Number of in-between frames.','5'],
  'morphology *'=>['Kernel for the Morphology Method chosen below.','Disk:2'],
  'oil paint *'=>['Radius in pixels.','3'],
  'sepia tone *'=>['Threshold.','80%'],
  'shadow *'=>['Opacity x sigma + x offset + y offset.','60x4+5+5'],
  'sketch *'=>['Radius x sigma + angle in degrees.','0x10+120'],
  'solarize *'=>['Threshold.','50%'],
  'stegano *'=>['Offset at which the clipboard image is hidden.','0'],
  'swirl *'=>['Degrees of swirl.','60'],
  'tint'=>['Blend percentage of the Fill Color below.','60'],
  'vignette *'=>['Radius x sigma + x offset + y offset.','0x20+10+10'],
  'wave *'=>['Amplitude x wavelength, in pixels.','10x100'],
  'wavelet denoise *'=>['Threshold.','5%']
);

my %EnhanceHints=
(
  'brightness *'=>['Percentage; 100 leaves the image unchanged.','120'],
  'brightness-contrast *'=>['Brightness x contrast, each from -100 to 100.','10x20'],
  'clahe *'=>['Tile width x height + number of bins + clip limit.','25x25%+128+3'],
  'contrast-stretch *'=>['Black point x white point.','2%x1%'],
  'gamma *'=>['Above 1 lightens the image, below 1 darkens it.','1.6'],
  'hue *'=>['Percentage; 100 leaves the image unchanged.','120'],
  'level *'=>['Black point, white point, gamma.','10%,90%,1.0'],
  'linear-stretch *'=>['Black point x white point.','2%x1%'],
  'retinex *'=>['Contrast x brightness + largest blur (16 to 250) + number of blurs (1 to 8). Best suited to dark, hazy, or low contrast photos.','1x1+240+3'],
  'saturation *'=>['Percentage; 100 leaves the image unchanged.','130'],
  'sigmoidal-contrast *'=>['Contrast x mid-point.','3x50%']
);

my %TransformHints=
(
  'affine *'=>['Six matrix values: sx, rx, ry, sy, tx, ty.','1,0.2,0,1,0,0'],
  'chop *'=>['Width x height + x + y of the region to remove.','20x20+0+0'],
  'crop *'=>['Width x height + x + y of the region to keep.','200x150+10+10'],
  'deskew'=>['Threshold.','40%'],
  'roll *'=>['Horizontal and vertical offset, in pixels.','+20+10'],
  'rotate *'=>['Degrees, clockwise.','45'],
  'shave *'=>['Width x height to remove from the edges.','10x10'],
  'shear *'=>['Horizontal x vertical shear, in degrees.','10x0'],
  'splice *'=>['Width x height + x + y of the space to insert.','20x20+0+0']
);

my %ResizeHints=
(
  'adaptive resize *'=>['Width x height, or a percentage.','50%'],
  'extent *'=>['Canvas width x height; the image is neither stretched nor shrunk.','800x600'],
  'liquid rescale *'=>['Width x height, or a percentage.','75x100%'],
  'resample *'=>['New resolution in dots per inch.','150'],
  'resize *'=>['Width x height, or a percentage. Append ! to ignore the aspect ratio.','50%'],
  'sample *'=>['Width x height, or a percentage.','50%'],
  'scale *'=>['Width x height, or a percentage.','50%'],
  'thumbnail *'=>['Width x height, or a percentage.','160x160']
);

my %DecorateHints=
(
  'border *'=>['Border width x height.','15x15'],
  'frame *'=>['Width x height + outer bevel + inner bevel.','15x15+3+3'],
  'raise *'=>['Width x height of the raised edge.','6x6'],
  'sunken *'=>['Width x height of the sunken edge.','6x6']
);

#
# Return the submit and reset buttons of a form.
#
sub SubmitRow
{
  my($action, $class) = @_;

  my($label);

  $label=EscapeHTML($ActionLabels{$action} || ucfirst($action));
  $action=EscapeHTML($action);
  $class='pt-2' unless defined($class);
  return(<<XXX);
<div class="d-flex flex-wrap gap-2 $class">
  <button type="submit" name="Action" value="$action" class="btn btn-primary px-4 py-2 fw-semibold shadow-sm">$label</button>
  <button type="reset" class="btn btn-outline-secondary px-4 py-2">Reset</button>
</div>
XXX
}

#
# Return a color field: the free-form ImageMagick color (a name, #rrggbb,
# rgb(...), none, ...) with a color picker beside it.  The picker has no
# name, so only the text field is submitted.
#
sub ColorField
{
  my($name, $default, $label) = @_;

  my($field);

  $field=$q->textfield(-class=>'form-control',-id=>$name,-name=>$name,
    -value=>$default,-size=>25,-placeholder=>$label,-autocomplete=>'off',
    -spellcheck=>'false');
  return(<<XXX);
<div class="input-group">
  <div class="form-floating">
    $field
    <label for="$name"><a href="$DocumentDirectory/Color.html" target="help" class="text-decoration-none">$label</a></label>
  </div>
  <input type="color" class="form-control form-control-color ms-color" data-color-for="$name" value="#ffffff" title="Pick a color" aria-label="Pick $label" />
</div>
XXX
}

#
# Return a group of radio buttons or checkboxes as a responsive grid of
# toggle buttons.  Arguments: type (radio or checkbox), name, label, values,
# default, target (the id of the field the options are a parameter for), and
# hints (what that field means for each option).  As with the CGI form
# helpers, the state of the current request takes precedence over the default.
#
sub ChoiceGroup
{
  my(%arguments) = @_;

  my($count, $hints, $html, $name, $role, %selected, $target, $type, @values);

  $type=$arguments{type} eq 'checkbox' ? 'checkbox' : 'radio';
  $name=$arguments{name};
  @values=@{$arguments{values}};
  $hints=$arguments{hints} || {};
  $target=defined($arguments{target}) ?
    ' data-target="' . EscapeHTML($arguments{target}) . '"' : '';
  @selected{grep { defined } $q->multi_param($name)}=();
  if ($type eq 'radio')
    {
      my $value=Param($name);

      %selected=defined($value) ? ($value=>1) : ();
    }
  %selected=() unless grep { exists($selected{$_}) } @values;
  %selected=($arguments{default}=>1)
    if !%selected && defined($arguments{default});
  $role=$type eq 'radio' ? 'radiogroup' : 'group';
  $html="<div class=\"mb-4\">\n";
  $html.="<div class=\"fw-bold mb-2\" id=\"$name-legend\">$arguments{label}</div>\n";
  $html.="<div class=\"ms-choices\" role=\"$role\" " .
    "aria-labelledby=\"$name-legend\"$target>\n";
  $count=0;
  for my $value (@values)
  {
    my($attributes, $hint, $id, $text, $uses);

    $id="$name-" . $count++;
    $text=$value;
    $uses=($text =~ s/\s*\*\z//) ? 1 : 0;
    $text=$ChoiceLabels{$text} || ucfirst($text);
    $hint=$hints->{$value};
    $attributes='';
    $attributes.=' checked="checked"' if exists($selected{$value});
    $attributes.=' data-param="1"' if $uses || $hint;
    $attributes.=' data-hint="' . EscapeHTML($hint->[0]) . '"' .
      ' data-example="' . EscapeHTML($hint->[1]) . '"' if $hint;
    $html.="<input type=\"$type\" class=\"btn-check\" name=\"$name\" " .
      "id=\"$id\" value=\"" . EscapeHTML($value) . "\"$attributes />" .
      "<label class=\"btn\" for=\"$id\">" . EscapeHTML($text) .
      ($uses ? '<span class="ms-star" title="Uses the parameter">*</span>' :
      '') . "</label>\n";
  }
  $html.="</div>\n</div>\n";
  return($html);
}

#
# The option, font, and format lists never change while a worker is alive, so
# query ImageMagick once per worker rather than once per form.
#
my(%OptionCache, @FontCache, @FormatCache, $GuidedFilter, $Retinex);

sub OptionList
{
  my($option) = @_;

  $OptionCache{$option}=[Image::Magick->QueryOption($option)]
    unless $OptionCache{$option};
  return(@{$OptionCache{$option}});
}

sub FontList
{
  @FontCache=Image::Magick->new->QueryFont() unless @FontCache;
  return(@FontCache);
}

sub FormatList
{
  @FormatCache=Image::Magick->new->QueryFormat() unless @FormatCache;
  return(@FormatCache);
}

#
# Drawing primitives a visitor may select.  The image primitive is excluded
# because it reads an arbitrary file or URL.
#
sub DrawPrimitives
{
  return(grep { !/^(?:image|undefined)\z/i } OptionList('primitive'));
}

#
# True if this ImageMagick release provides the guided filter.
#
sub HasGuidedFilter
{
  $GuidedFilter=(Image::Magick->new->can('GuidedFilter') ? 1 : 0)
    unless defined($GuidedFilter);
  return($GuidedFilter);
}

#
# True if this ImageMagick release provides the multiscale retinex.
#
sub HasRetinex
{
  $Retinex=(Image::Magick->new->can('Retinex') ? 1 : 0)
    unless defined($Retinex);
  return($Retinex);
}

#
# Return an unguessable 128 hex digit token.  Work directories and sessions
# are named by these tokens and knowing the name is the only access control,
# so they are drawn from the kernel CSPRNG rather than rand().
#
sub RandomToken
{
  my($digest, $entropy);

  $entropy='';
  if (open(my $fh,'<:raw','/dev/urandom'))
    {
      sysread($fh,$entropy,32);
      close($fh);
    }
  if (length($entropy) != 32)
    {
      #
      # No kernel CSPRNG (non-Unix host): fall back to weaker entropy.
      #
      $entropy=join(':',$q->remote_addr(),rand(),rand(),rand(),rand());
    }
  $digest=Digest::SHA3->new(512);
  $digest->add($HashDigestSalt,$entropy,time(),$$);
  return($digest->hexdigest);
}

#
# Reduce a client or remote filename to a safe basename: no directories, no
# dots (so the server never sees a double extension such as x.php.png), and
# none of the characters ImageMagick treats specially in a filename.
#
sub SafeBasename
{
  my($name) = @_;

  $name='' unless defined($name);
  $name=~s/[^A-Za-z0-9_-]+/_/g;
  $name=~s/^[_-]+//;
  $name=substr($name,0,64);
  $name='image' unless length($name);
  $name.='_image' if $name =~ /^(?:MagickStudio|Animate)\z/i;  # reserved
  return($name);
}

#
# ImageMagick reads text that begins with '@' from the named file.
#
sub SafeText
{
  my($text) = @_;

  Error('Your text contains a prohibited value','text may not begin with @')
    if defined($text) && ($text =~ /^\s*\@/);
  return($text);
}

#
# True if the path names a work directory created by CreateWorkDirectory().
#
sub IsWorkPath
{
  my($path) = @_;

  my($workarea);

  $workarea=$DocumentRoot . $DocumentDirectory . '/workarea';
  return(0) unless defined($path);
  return($path =~ m{^\Q$workarea\E/[0-9a-f]{128}\z} ? 1 : 0);
}

#
# Return the validated work directory of this request, optionally making it
# the current directory.
#
sub WorkPath
{
  my($enter) = @_;

  my($path);

  $path=Param('Path');
  Error('Your image has expired',Param('Name')) unless IsWorkPath($path);
  if ($enter)
    {
      chdir($path) || Error('Your image has expired',Param('Name'));
    }
  return($path);
}

#
# Return the session state filename, or undef if the session identifier or
# tool type is not well formed.
#
sub SessionFile
{
  my($session, $tooltype) = @_;

  return(undef) unless defined($session) && ($session =~ /^[0-9a-f]{128}\z/);
  return(undef) unless defined($tooltype) && ($tooltype =~ /^[A-Za-z]+\z/);
  return($DocumentRoot . $DocumentDirectory .
    "/session_info/$session.$tooltype");
}

#
# Validate the parameters every tool relies on before anything uses them in
# a filename, a URL, or a page.
#
sub ValidateRequest
{
  my($name, $value);

  $value=Param('SessionID');
  $q->delete('SessionID') if defined($value) &&
    ($value !~ /^[0-9a-f]{128}\z/);
  $value=Param('ToolType');
  $q->delete('ToolType') if defined($value) && !$ToolTypes{$value};
  $value=Param('Magick');
  $q->delete('Magick') if defined($value) &&
    ($value !~ /^[A-Za-z0-9][A-Za-z0-9+-]{0,31}\z/);
  $value=Param('Name');
  $q->param(-name=>'Name',-value=>SafeBasename($value)) if defined($value);
  $value=Param('Path');
  if (defined($value) && !IsWorkPath($value))
    {
      $q->delete('Path');
      Error('Your image has expired',Param('Name'));
    }
  for $name ($q->param)
  {
    next if $UploadFields{$name};
    for $value ($q->multi_param($name))
    {
      Error('Your request contains prohibited characters',$name)
        if $value =~ /\0/;
      next if $name eq 'Comment';  # checked where it is used
      next if ($name eq 'Color') && ($value eq '@clipboard');
      #
      # ImageMagick reads text, kernels, and fill patterns that begin with
      # '@' from the named file.
      #
      Error('Your request contains a prohibited value',
        "$name may not begin with \@") if $value =~ /^\s*\@/;
    }
  }
}

#
# Ensure the requested image area is within bounds.  A percentage is relative
# to the image it is applied to, so pass that image when there is one.
#
sub CheckImageArea
{
  my($geometry, $image) = @_;

  my($area, $frame_area, $height, $width);

  return unless defined($geometry);
  #
  # ImageMagick accepts reals and exponents (1e4x1e4), and either dimension may
  # be absent or zero.
  #
  ($width,$height)=$geometry =~ /((?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?)/gi;
  $width=$height unless $width > 0;
  $height=$width unless $height > 0;
  if ($geometry =~ /\^/)
    {
      #
      # Minimum dimensions: the smaller one is scaled up to suit the larger.
      #
      $width=$height if $width < $height;
      $height=$width;
    }
  $area=$width*$height;
  if ($image && ($geometry =~ /%/))
    {
      #
      # Scale the largest frame by the requested percentages.
      #
      $frame_area=0;
      for my $frame (@$image)
      {
        my($columns, $rows)=$frame->Get('columns','rows');

        $frame_area=$columns*$rows if ($columns*$rows) > $frame_area;
      }
      $area=$frame_area*$area/10000.0;
    }
  Error('Image area exceeds maximum allowable',Param('Name'))
    if $area > (1024*$MaxImageArea);
}

#
# Ensure the image area is within bounds after it is resampled to a density.
#
sub CheckResampleArea
{
  my($density, $image) = @_;

  my($x_density, $y_density);

  ($x_density,$y_density)=$density =~
    /((?:\d+\.?\d*|\.\d+)(?:e[-+]?\d+)?)/gi;
  $y_density=$x_density unless $y_density > 0;
  for my $frame (@$image)
  {
    my($columns, $rows, $x_resolution, $y_resolution)=
      $frame->Get('columns','rows','x-resolution','y-resolution');

    #
    # ImageMagick assumes 72 dots per inch if the image has no resolution.
    #
    $x_resolution=72.0 unless $x_resolution > 0;
    $y_resolution=72.0 unless $y_resolution > 0;
    Error('Image area exceeds maximum allowable',Param('Name'))
      if ($columns*$x_density/$x_resolution)*($rows*$y_density/$y_resolution) >
         (1024*$MaxImageArea);
  }
}

#
# Ensure the image extent (width*height summed over all frames) is within
# bounds before the pixels are read.
#
sub CheckImageExtent
{
  my($image, $filename) = @_;

  my($extent, @extents, $i);

  @extents=$image->Ping($filename);
  $extent=0;
  for ($i=0; $i < $#extents; $i+=4) { $extent+=$extents[$i]*$extents[$i+1]; }
  Error('Image extent exceeds maximum allowable',Param('Name'))
    if $extent > (1024*$MaxImageExtent);
}

#
# Validate the coordinates of a drawing primitive.  They are appended to an
# MVG program, so anything that could start another MVG statement (notably
# the image primitive, which reads arbitrary files and URLs) is refused.
#
sub CheckDrawPoints
{
  my($primitive, $points) = @_;

  Error('Unsupported drawing primitive',$primitive) unless
    grep { lc($_) eq lc($primitive) } DrawPrimitives();
  Error('Your coordinates contain prohibited characters')
    if $points =~ /[\x00-\x08\x0b-\x1f\\]/;
  if (lc($primitive) eq 'text')
    {
      Error('Invalid text coordinates',"expected x,y 'text'") unless
        $points =~ /^\s*[-+]?[\d.]+\s*[\s,]\s*[-+]?[\d.]+\s+(?:'([^']*)'|"([^"]*)"|([^\s'"]+))\s*\z/;
      SafeText(defined($1) ? $1 : defined($2) ? $2 : $3);
    }
  else
    {
      Error('Your coordinates contain prohibited characters')
        if $points =~ /[\@`{}()#]/;
      for my $word ($points =~ /([A-Za-z]{2,})/g)
      {
        next if $word =~ /^[MmZzLlHhVvCcSsQqTtAa]+\z/;  # path commands
        next if $word =~ /^(?:point|replace|floodfill|filltoborder|reset)\z/i;
        Error('Your coordinates contain a prohibited keyword',$word);
      }
    }
  return($points);
}

#
# Validate an output format and return it in lower case.
#
sub CheckWriteFormat
{
  my($format) = @_;

  $format=lc($format);
  Error('Unsupported image format',$format) unless
    ($format =~ /^[a-z0-9][a-z0-9+-]*\z/) && !$UnsafeFormats{$format} &&
    (grep { lc($_) eq $format } FormatList(),'jpg');
  return($format);
}

#
# True if the packed address is publicly routable.  Loopback, private,
# link-local (cloud metadata), carrier-grade NAT, multicast, and reserved
# ranges are not.
#
sub IsPublicAddress
{
  my($family, $address) = @_;

  my(@o);

  if ($family == AF_INET)
    {
      @o=unpack('C4',$address);
      return(0) if scalar(@o) != 4;
      return(0) if ($o[0] == 0) || ($o[0] == 10) || ($o[0] == 127);
      return(0) if $o[0] >= 224;
      return(0) if ($o[0] == 100) && (($o[1] & 0xc0) == 64);
      return(0) if ($o[0] == 169) && ($o[1] == 254);
      return(0) if ($o[0] == 172) && (($o[1] & 0xf0) == 16);
      return(0) if ($o[0] == 192) && ($o[1] == 168);
      return(0) if ($o[0] == 192) && ($o[1] == 0) && ($o[2] == 0);
      return(0) if ($o[0] == 198) && (($o[1] & 0xfe) == 18);
      return(1);
    }
  @o=unpack('C16',$address);
  return(0) if scalar(@o) != 16;
  if (!grep { $_ != 0 } @o[0..9])
    {
      #
      # IPv4-mapped (::ffff:a.b.c.d), IPv4-compatible, :: and ::1.
      #
      return(IsPublicAddress(AF_INET,substr($address,12)))
        if (($o[10] == 0xff) && ($o[11] == 0xff)) ||
           (($o[10] == 0) && ($o[11] == 0));
    }
  return(IsPublicAddress(AF_INET,substr($address,12)))  # NAT64 64:ff9b::/96
    if ($o[0] == 0) && ($o[1] == 0x64) && ($o[2] == 0xff) && ($o[3] == 0x9b);
  return(0) if ($o[0] & 0xfe) == 0xfc;  # unique local fc00::/7
  return(0) if ($o[0] == 0xfe) && (($o[1] & 0xc0) == 0x80);  # link-local
  return(0) if $o[0] == 0xff;  # multicast
  return(1);
}

#
# Return undef if every address of the host is publicly routable, otherwise
# the reason it is refused.
#
sub CheckHost
{
  my($host) = @_;

  my($address, $error, $family, @results);

  return('missing host name') unless defined($host) && length($host);
  return(undef) if $AllowPrivateURLs;
  ($error,@results)=getaddrinfo($host,'',{socktype=>SOCK_STREAM});
  return('unable to resolve host name') if $error || !@results;
  for my $result (@results)
  {
    $family=$result->{family};
    if ($family == AF_INET)
      { (undef,$address)=unpack_sockaddr_in($result->{addr}); }
    elsif ($family == AF_INET6)
      { (undef,$address)=unpack_sockaddr_in6($result->{addr}); }
    else
      { return('unsupported address family'); }
    return('host is not publicly reachable')
      unless IsPublicAddress($family,$address);
  }
  return(undef);
}

#
# Return undef if the URL may be retrieved on behalf of a visitor, otherwise
# the reason it is refused.
#
sub CheckURL
{
  my($url) = @_;

  my($port, $scheme, $uri);

  $uri=URI->new("$url");
  $scheme=lc($uri->scheme);
  return('only http and https URLs are supported')
    unless ($scheme eq 'http') || ($scheme eq 'https');
  return('URLs with embedded credentials are not supported')
    if defined($uri->userinfo);
  $port=$uri->port;
  return('port is not permitted')
    unless ($port == 80) || ($port == 443) || ($port >= 1024);
  return(CheckHost($uri->host));
}

#
# Return the user agent used for every retrieval made on behalf of a visitor.
# Each request, including each redirect hop, is revalidated, and the response
# size is capped.
#
my($FetchAgent);

sub FetchAgent
{
  return($FetchAgent) if $FetchAgent;
  $FetchAgent=LWP::UserAgent->new(agent=>'MagickStudio/1.0 ',
    timeout=>$Timeout,max_size=>1024*$MaxFilesize,max_redirect=>3,
    protocols_allowed=>['http','https']);
  $FetchAgent->env_proxy if $ENV{'http_proxy'};
  $FetchAgent->add_handler(request_send=>sub
  {
    my($request) = @_;

    my $reason=CheckURL($request->uri);
    return(HTTP::Response->new(403,"Forbidden ($reason)"))
      if defined($reason);
    return;
  });
  return($FetchAgent);
}

#
# Retrieve a remote URL to a local file.
#
sub FetchURL
{
  my($url, $filename) = @_;

  my($reason, $response);

  $reason=CheckURL($url);
  Error('Unable to retrieve URL',$reason) if defined($reason);
  $response=FetchAgent()->get($url,':content_file'=>$filename);
  if (!$response->is_success)
    {
      unlink($filename);
      Error('Unable to retrieve URL',$response->status_line);
    }
  if ($response->header('Client-Aborted') || $response->header('X-Died'))
    {
      unlink($filename);
      Error('Image size exceeds maximum allowable',$url);
    }
  return($response);
}

#
# Read the second image of a compare or composite operation from a remote
# URL, an uploaded file, or the clipboard.
#
sub ReadOperandImage
{
  my($field, $operation) = @_;

  my($filename, $handle, $operand, $status);

  $operand=Image::Magick->new;
  $handle=$q->upload($field . 'File');
  if (Param($field . 'URL'))
    {
      $filename=Param($field . 'URL');
      FetchURL($filename,'MagickStudio.dat');
    }
  elsif (defined($handle))
    {
      $filename=Param($field . 'File');
      copy($handle,'MagickStudio.dat') ||
        Error("Unable to $operation image",$filename);
    }
  elsif (Param('Clipboard') eq 'on')
    {
      $filename=$DocumentRoot . $DocumentDirectory . '/clipboard/' .
        Param('SessionID') . '.mpc';
      $status=$operand->Read($filename);
      Error("Unable to $operation image",'the clipboard is empty')
        if $#$operand < 0;
      return($operand);
    }
  else
    {
      Error("Unable to $operation image",
        'select a file, a URL, or the clipboard image');
    }
  Error('Unable to read image file',$filename)
    unless (-f 'MagickStudio.dat') && (-s 'MagickStudio.dat');
  Error('Image size exceeds maximum allowable',$filename)
    unless (-s 'MagickStudio.dat') < (1024*$MaxFilesize);
  CheckImageExtent($operand,'MagickStudio.dat');
  $status=$operand->Read('MagickStudio.dat');
  unlink('MagickStudio.dat');
  Error('Unable to read your image',$filename) if $#$operand < 0;
  return($operand);
}

#
# Expire stale work files.  Each worker looks at most once a minute, and a
# shared stamp file ensures only one worker per minute actually sweeps.
#
sub ExpireWorkFiles
{
  my($now, $path, $stamp);

  $now=time();
  return if ($now-$LastExpireSweep) < 60;
  $LastExpireSweep=$now;
  if ($ExpireStampFile && open($stamp,'+>>',$ExpireStampFile))
    {
      my($last);

      if (!flock($stamp,LOCK_EX | LOCK_NB))
        {
          close($stamp);  # another worker is sweeping right now
          return;
        }
      seek($stamp,0,SEEK_SET);
      $last=<$stamp>;
      if (defined($last) && ($last =~ /^(\d+)/) && (($now-$1) < 60))
        {
          close($stamp);
          return;
        }
      truncate($stamp,0);
      print $stamp "$now\n";
    }
  $path=$DocumentRoot . $DocumentDirectory;
  ExpireFiles("$path/workarea",$ExpireThreshold);
  ExpireFiles("$path/clipboard",$ExpireThreshold);
  ExpireFiles("$path/tmp",$ExpireThreshold);
  ExpireFiles("$path/session_info",7*$ExpireThreshold);
  ExpireFiles("$path/comments",14*$ExpireThreshold);
  close($stamp) if $stamp;
}

#
# Annotate image.
#
sub Annotate
{
  my($antialias, $density, $direction, $fill, $font, $geometry, $gravity,
    $image, $kerning, $interline_spacing, $interword_spacing, $path,
    $pointsize, $rotate, $scale, $skew_x, $skew_y, $status, $stroke,
    $strokewidth, $text, $translate, $undercolor);

  #
  # Read image.
  #
  $path=WorkPath(1);
  $image=Image::Magick->new;
  $status=$image->Read("$path/MagickStudio.mpc");
  Error($status,Param('Name')) if $#$image < 0;
  #
  # Annotate image.
  #
  $antialias='false';
  $antialias='true' if Param('Antialias') eq 'on';
  $density='90';
  $density=Param('Density') if Param('Density');
  $direction=Param('Direction');
  $fill='none';
  $fill=Param('Fill') if Param('Fill');
  FetchURL(Param('FontURL'),'MagickStudio.ttf')
    if Param('FontURL') =~ m{^https?://[^/]}i;
  $font="\@MagickStudio.ttf" if -e 'MagickStudio.ttf';
  $font=($image->QueryFont(Param('Font')))[10] unless -e 'MagickStudio.ttf';
  $font=$DefaultFont unless length($font);
  $geometry='+0+0';
  $geometry=Param('Geometry') if Param('Geometry');
  $gravity=Param('Gravity');
  $pointsize=int(Param('Pointsize'));
  $kerning=0.0;
  $kerning=Param('Kerning') if Param('Kerning');
  $interline_spacing=0.0;
  $interline_spacing=Param('InterlineSpacing') if
    Param('InterlineSpacing');
  $interword_spacing=0.0;
  $interword_spacing=Param('InterwordSpacing') if
    Param('InterwordSpacing');
  $rotate=0.0;
  $rotate=Param('Rotate') if Param('Rotate');
  $scale='1.0, 1.0';
  $scale=Param('Scale') if Param('Scale');
  $stroke='none';
  $stroke=Param('Stroke') if Param('Stroke');
  $skew_x=0.0;
  $skew_x=Param('SkewX') if Param('SkewX');
  $skew_y=0.0;
  $skew_y=Param('SkewY') if Param('SkewY');
  $strokewidth=1;
  $strokewidth=Param('StrokeWidth') if Param('StrokeWidth');
  $text=Param('Text');
  $translate='0.0, 0.0';
  $translate=Param('Translate') if Param('Translate');
  $undercolor='none';
  $undercolor=Param('Undercolor') if Param('Undercolor');
  if (Param('Polaroid') eq 'on')
    {
      $status=$image->Polaroid(caption=>$text,font=>$font,fill=>$fill,
        stroke=>$stroke,strokewidth=>$strokewidth,pointsize=>$pointsize,
        angle=>$rotate,gravity=>$gravity,
        background=>Param('BackgroundColor'));
    }
  else
    {
      $status=$image->Annotate(text=>$text,geometry=>$geometry,font=>$font,
        fill=>$fill,stroke=>$stroke,strokewidth=>$strokewidth,
        undercolor=>$undercolor,pointsize=>$pointsize,density=>$density,
        gravity=>$gravity,kerning=>$kerning,
        'interline-spacing'=>$interline_spacing,
        'interword-spacing'=>$interword_spacing,translate=>$translate,
        scale=>$scale,rotate=>$rotate,skewX=>$skew_x,skewY=>$skew_y,
        antialias=>$antialias,direction=>$direction);
    }
  Error($status,Param('Name')) if "$status";
  #
  # Write image.
  #
  CreateWorkDirectory(1);
  Header(GetTitle($image));
  $status=$image->Write(filename=>'MagickStudio.mpc');
  Error($status,Param('Name')) if "$status";
  ViewForm($image);
}

#
# Annotate image form.
#
sub AnnotateForm
{
  my(@fonts);

  #
  # Display annotate form.
  #
  Header(GetTitle(undef));
  print <<XXX;
<div class="card shadow-sm border-0 mb-4">
  <div class="card-body p-4">
    <h1 class="h5 card-title fw-bold mb-3">Annotate Image</h1>
    <p class="card-text text-secondary mb-0">To <a href="$DocumentDirectory/Annotate.html" target="help" class="text-decoration-none">annotate</a> your image with text, enter your text and location below and press <strong>Annotate</strong>. Configure optional styling parameters as needed.</p>
  </div>
</div>
XXX
  ;
  print $q->start_form(-method=>'POST', -class=>'needs-validation');
  print $q->hidden(-name=>'CacheID'), "\n";
  print $q->hidden(-name=>'SessionID'), "\n";
  print $q->hidden(-name=>'Path'), "\n";
  print $q->hidden(-name=>'ToolType'), "\n";
  print $q->hidden(-name=>'Name'), "\n";
  print $q->hidden(-name=>'Magick'), "\n";
  
  print "<div class=\"card shadow-sm border-0 mb-4\">\n";
  print "<div class=\"card-body p-4\">\n";
  print "<div class=\"form-floating mb-3\">\n";
  print $q->textarea(-class=>'form-control',-id=>'Text',-name=>'Text',-columns=>50,-rows=>3,-placeholder=>'Text',-style=>'height: 100px;'), "\n";
  print "<label for=\"Text\">Text to Annotate</label>\n";
  print "</div>\n";
  
  print "<div class=\"row g-3 mb-3\">\n";
  print "<div class=\"col-md-6\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Geometry',-name=>'Geometry',-size=>25,-value=>'+0+0',-placeholder=>'Offset'), "\n";
  print "<label for=\"Geometry\">Offset</label>\n";
  print "</div>\n";
  print "</div>\n";
  
  my @types=OptionList('gravity');
  print "<div class=\"col-md-6\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'Gravity',-name=>'Gravity',-values=>[@types],-default=>'SouthEast'), "\n";
  print "<label for=\"Gravity\">Gravity</label>\n";
  print "</div>\n";
  print "</div>\n";
  print "</div>\n";

  print SubmitRow('annotate');
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"card shadow-sm border-0 mb-4\">\n";
  print "<div class=\"card-header bg-body-tertiary fw-bold border-0 py-3 px-4\">Annotate Properties</div>\n";
  print "<div class=\"card-body p-4\">\n";
  print "<div class=\"row g-3 mb-3\">\n";
  print "<div class=\"col-md-4\">\n";
  print ColorField('Fill','white','Fill Color');
  print "</div>\n";
  print "<div class=\"col-md-4\">\n";
  print ColorField('Stroke','none','Stroke Color');
  print "</div>\n";
  print "<div class=\"col-md-4\">\n";
  print ColorField('Undercolor','none','Undercolor');
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"row g-3 mb-3\">\n";
  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Pointsize',-name=>'Pointsize',-value=>'24',-size=>25,-placeholder=>'PointSize'), "\n";
  print "<label for=\"Pointsize\">PointSize</label>\n";
  print "</div>\n";
  print "</div>\n";
  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Density',-name=>'Density',-value=>'90',-size=>25,-placeholder=>'Density'), "\n";
  print "<label for=\"Density\">Density</label>\n";
  print "</div>\n";
  print "</div>\n";
  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'StrokeWidth',-name=>'StrokeWidth',-value=>'0',-size=>25,-placeholder=>'Stroke Width'), "\n";
  print "<label for=\"StrokeWidth\">Stroke Width</label>\n";
  print "</div>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"row g-3 mb-3\">\n";
  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Kerning',-name=>'Kerning',-value=>'0',-size=>25,-placeholder=>'Kerning'), "\n";
  print "<label for=\"Kerning\">Kerning</label>\n";
  print "</div>\n";
  print "</div>\n";
  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'InterlineSpacing',-name=>'InterlineSpacing',-value=>'0',-size=>25,-placeholder=>'Interline Spacing'), "\n";
  print "<label for=\"InterlineSpacing\">Interline Spacing</label>\n";
  print "</div>\n";
  print "</div>\n";
  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'InterwordSpacing',-name=>'InterwordSpacing',-value=>'0',-size=>25,-placeholder=>'Interword Spacing'), "\n";
  print "<label for=\"InterwordSpacing\">Interword Spacing</label>\n";
  print "</div>\n";
  print "</div>\n";
  print "</div>\n";

  @fonts=FontList();
  my @directions=OptionList('direction');
  print "<div class=\"row g-3 mb-3\">\n";
  print "<div class=\"col-md-6\">\n";
  print "<label for=\"Font\" class=\"form-label small text-body-secondary mb-1\"><a href=\"$DocumentDirectory/fonts/\" class=\"ms-help\">Font</a></label>\n";
  print "<input type=\"search\" class=\"form-control form-control-sm mb-2\" placeholder=\"Type to filter fonts\" aria-label=\"Filter fonts\" data-filter-for=\"Font\" autocomplete=\"off\" />\n";
  print $q->scrolling_list(-class=>'form-select',-id=>'Font',-name=>'Font',-values=>[@fonts],-size=>7), "\n";
  print "<div class=\"form-floating mt-2\">\n";
  print $q->textfield(-class=>'form-control',-id=>'FontURL',-name=>'FontURL',-size=>25,-placeholder=>'Font URL',-inputmode=>'url',-autocomplete=>'off',-spellcheck=>'false'), "\n";
  print "<label for=\"FontURL\">Custom Font URL (optional)</label>\n";
  print "<div class=\"form-text\">A TrueType or OpenType font on the web, used instead of the font selected above.</div>\n";
  print "</div>\n";
  print "</div>\n";
  print "<div class=\"col-md-6\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'Direction',-name=>'Direction',-values=>[@directions]), "\n";
  print "<label for=\"Direction\">Direction</label>\n";
  print "</div>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"row g-3 mb-3\">\n";
  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Translate',-name=>'Translate',-value=>'0.0, 0.0',-size=>25,-placeholder=>'Translate'), "\n";
  print "<label for=\"Translate\">Translate</label>\n";
  print "</div>\n";
  print "</div>\n";
  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Scale',-name=>'Scale',-value=>'1.0, 1.0',-size=>25,-placeholder=>'Scale'), "\n";
  print "<label for=\"Scale\">Scale</label>\n";
  print "</div>\n";
  print "</div>\n";
  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Rotate',-name=>'Rotate',-value=>'0.0',-size=>25,-placeholder=>'Rotate'), "\n";
  print "<label for=\"Rotate\">Rotate</label>\n";
  print "</div>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"row g-3 mb-3\">\n";
  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'SkewX',-name=>'SkewX',-value=>'0.0',-size=>25,-placeholder=>'Skew X'), "\n";
  print "<label for=\"SkewX\">Skew X</label>\n";
  print "</div>\n";
  print "</div>\n";
  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'SkewY',-name=>'SkewY',-value=>'0.0',-size=>25,-placeholder=>'Skew Y'), "\n";
  print "<label for=\"SkewY\">Skew Y</label>\n";
  print "</div>\n";
  print "</div>\n";
  print "<div class=\"col-md-4\">\n";
  print ColorField('BackgroundColor','none','Background Color');
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"mt-4\">\n";
  print "<h6 class=\"fw-bold mb-3\">Miscellaneous options</h6>\n";
  print "<div class=\"form-check mb-2\">\n";
  print $q->checkbox(-class=>'form-check-input',-name=>'Antialias',-label=>' Antialias text.',-checked=>'true'), "\n";
  print "</div>\n";
  print "<div class=\"form-check\">\n";
  print $q->checkbox(-class=>'form-check-input',-name=>'Polaroid',-label=>' Simulate a Polaroid picture.'), "\n";
  print "</div>\n";
  print "</div>\n";

  print "</div>\n";
  print "</div>\n";
  print SubmitRow('annotate','mb-4');
  print $q->end_form, "\n";
  Trailer(1);
}

#
# Suspend service during restricted hours.
#
sub CheckStudioHours
{
  my($hour, $url);

  $hour=(localtime)[2];
  return unless ($hour >= 18) && ($hour < 23);
  $url=$q->self_url . "&Action=" . uri_escape("$action");
  Header("Please Stand By...",-refresh=>"600; URL=$url");
  print <<XXX;
<div class="alert alert-warning shadow-sm border-0 p-4" role="alert">
  <h4 class="alert-heading fw-bold mb-2">Restricted Operating Hours</h4>
  <p class="mb-0"><code>ImageMagick Studio</code> has restricted access from 6PM until 11PM EST. We have temporarily <i>suspended</i> processing. Shortly after 11PM, processing <var>automagically</var> continues and your image will be returned.</p>
</div>
XXX
  ;
  Trailer(undef);
}

#
# Suspend service if Studio is too busy.
#
sub CheckStudioStatus
{
  my($load_average, $refresh_rate, $url);

  $load_average=GetLoadAverage();
  return unless $load_average > 2*$LoadAverageThreshold;
  $refresh_rate=int($load_average);
  $url=$q->self_url . "&Action=" . uri_escape("$action");
  Header("Please Stand By...",-refresh=>"$refresh_rate; URL=$url",
    -status=>'503 Service Unavailable',-Retry_After=>$refresh_rate,
    -Cache_Control=>'no-store');
  print <<XXX;
<div class="alert alert-danger shadow-sm border-0 p-4 mb-4" role="alert">
  <h4 class="alert-heading fw-bold mb-2">Server Busy</h4>
  <p class="mb-0"><code>ImageMagick Studio</code> is busy serving other requests. Processing has been temporarily suspended.</p>
</div>
<div class="card shadow-sm border-0 mb-4">
  <div class="card-body p-0">
    <table class="table table-hover mb-0 text-center">
      <thead class="table-light">
        <tr>
          <th>Load Average</th>
          <th>Threshold</th>
        </tr>
      </thead>
      <tbody>
        <tr>
          <td class="fw-semibold">$load_average</td>
          <td class="fw-semibold">$LoadAverageThreshold</td>
        </tr>
      </tbody>
    </table>
  </div>
</div>
<p class="text-secondary">When the load average drops below the threshold, processing will automatically continue. Retrying in $refresh_rate seconds.</p>
XXX
  ;
  Trailer(undef);
}

#
# Choose a MagickStudio tool.
#
sub ChooseTool
{
  my ($function, $tooltype, %Tools);

  %Tools=
  (
    'Upload'=>\&Upload,
    'Download'=>\&Download,
    'View'=>\&View,
    'Identify'=>\&Identify,
    'Colormap'=>\&Colormap,
    'Resize'=>\&Resize,
    'Transform'=>\&Transform,
    'Enhance'=>\&Enhance,
    'Effects'=>\&Effects,
    'FX'=>\&Effects,
    'Decorate'=>\&Decorate,
    'Annotate'=>\&Annotate,
    'Draw'=>\&Draw,
    'Composite'=>\&Composite,
    'Compare'=>\&Compare,
    'Comment'=>\&Comment
  );

  $tooltype=Param('ToolType');
  View() unless defined($tooltype);
  Error('Unable to mogrify image','path is not defined')
    unless Param('Path');
  SaveQueryState(Param('SessionID'),$tooltype);
  $function=$Tools{$tooltype};
  &$function() if defined($function);
  Error('Request failed due to malformed query');
}

#
# Colormap image.
#
sub Colormap
{
  my($colors, $colorspace, $dither, $global_colormap, $image, $levels,
    %options, $parameter, $path, $status, $transparent_color);

  #
  # Read image.
  #
  $path=WorkPath(1);
  $image=Image::Magick->new;
  $status=$image->Read("$path/MagickStudio.mpc");
  Error($status,Param('Name')) if $#$image < 0;
  #
  # Quantize image.
  #
  grep($options{$_}++,$q->multi_param('Options'));
  $colors=Param('Parameter');
  $dither='None';
  $dither='Riemersma' if $options{'dither'};
  $global_colormap='false';
  $global_colormap='true' if $options{'global colormap'};
  $colorspace='sRGB';
  $colorspace=Param('Colorspace') if Param('Colorspace');
  $colorspace='Gray' if $options{'gray'};
  $parameter=Param('Parameter');
  $transparent_color='none';
  $transparent_color=Param('TransparentColor') if
    Param('TransparentColor');
  if ($options{'black & white'})
    {
      $colors='2';
      $colorspace='Gray';
    }
  $colorspace='Transparent' if $options{'preserve transparent pixels'};
  if ($options{'map to clipboard'})
    {
      my($colorcube, $filename);

      #
      # Map to the clipboard image.
      #
      $filename=$DocumentRoot . $DocumentDirectory . '/clipboard/' .
        Param('SessionID') . '.mpc';
      $colorcube=Image::Magick->new;
      $status=$colorcube->Read($filename);
      Error($status,Param('Name')) if $#$colorcube < 0;
      $image->Remap(image=>$colorcube);
    }
  if ($options{'netscape color cube'})
    {
      my($colorcube);

      #
      # Map to the Netscape colorcube.
      #
      $colorcube=Image::Magick->new;
      $status=$colorcube->Read('netscape:');
      Error($status,Param('Name')) if $#$colorcube < 0;
      $image->Remap(image=>$colorcube);
    }
  for ($levels=1; ($levels < 256) &&
       ((($levels+1)*($levels+1)*($levels+1)) < $colors); $levels++)
  {
  }
  $status=$image->OrderedDither($parameter) if $options{'ordered dither'};
  $status=$image->Posterize(levels=>$levels,dither=>$dither) if
    $options{'posterize'};
  $status=$image->Segment(colorspace=>$colorspace) if $options{'segment'};
  $status=$image->Kmeans($parameter) if $options{'kmeans'};
  $status=$image->Quantize(colors=>$colors,dither=>$dither,
    global=>$global_colormap,colorspace=>$colorspace,'transparent-color'=>$transparent_color);
  Error($status,Param('Name')) if "$status";
  #
  # Write image.
  #
  CreateWorkDirectory(1);
  Header(GetTitle($image));
  $status=$image->Write(filename=>'MagickStudio.mpc');
  Error($status,Param('Name')) if "$status";
  ViewForm($image);
}

#
# Colormap form.
#
sub ColormapForm
{
  my(@OptionTypes);

  @OptionTypes=
  [
    'black & white',
    'dither',
    'global colormap',
    'gray',
    'kmeans',
    'map to clipboard',
    'netscape color cube',
    'ordered dither',
    'posterize',
    'preserve transparent pixels',
    'segment'
  ];

  #
  # Display Colormap form.
  #
  Header(GetTitle(undef));
  print <<XXX;
<div class="card shadow-sm border-0 mb-4">
  <div class="card-body p-4">
    <h1 class="h5 card-title fw-bold mb-3">Colormap Settings</h1>
    <p class="card-text text-secondary mb-0">Select options for creating or altering the image <a href="$DocumentDirectory/Colormap.html" target="help" class="text-decoration-none">colormap</a>. Options include color reduction, dithering, or grayscale conversion. Press <strong>Apply Colormap</strong> when ready.</p>
  </div>
</div>
XXX
  ;
  print $q->start_form(-method=>'POST');
  print $q->hidden(-name=>'CacheID'), "\n";
  print $q->hidden(-name=>'SessionID'), "\n";
  print $q->hidden(-name=>'Path'), "\n";
  print $q->hidden(-name=>'ToolType'), "\n";
  print $q->hidden(-name=>'Name'), "\n";
  print $q->hidden(-name=>'Magick'), "\n";
  print $q->hidden(-name=>'Action',-class=>'btn btn-primary',-value=>'quantize'), "\n";
  
  print "<div class=\"card shadow-sm border-0 mb-4\">\n";
  print "<div class=\"card-body p-4\">\n";
  print "<div class=\"form-floating mb-3\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Parameter',-name=>'Parameter',-size=>25,-value=>'256',-placeholder=>'Parameter'), "\n";
  print "<label for=\"Parameter\">Number of Colors</label>\n";
  print "<div class=\"form-text\">The number of colors to keep. Ordered dither and kmeans read their own parameter from this field instead.</div>\n";
  print "</div>\n";

  print ChoiceGroup(type=>'checkbox',name=>'Options',label=>"Options",
    values=>$OptionTypes[0],default=>'dither');

  print SubmitRow('quantize');
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"card shadow-sm border-0 mb-4\">\n";
  print "<div class=\"card-header bg-body-tertiary fw-bold border-0 py-3 px-4\">Colormap Properties</div>\n";
  print "<div class=\"card-body p-4\">\n";
  print "<div class=\"row g-3\">\n";
  print "<div class=\"col-md-6\">\n";
  print ColorField('TransparentColor','none','Transparent Color');
  print "</div>\n";
  
  my @types=OptionList('colorspace');
  print "<div class=\"col-md-6\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'Colorspace',-name=>'Colorspace',-values=>[@types],-default=>'sRGB'), "\n";
  print "<label for=\"Colorspace\"><a href=\"https://imagemagick.org/command-line-options/#colorspace\" target=\"help\" class=\"text-decoration-none\">Colorspace</a></label>\n";
  print "</div>\n";
  print "</div>\n";
  print "</div>\n";
  print "</div>\n";
  print "</div>\n";
  print SubmitRow('quantize','mb-4');
  print $q->end_form, "\n";
  Trailer(1);
}

#
# Comment.
#
sub Comment
{
  my($comment, $filename);

  $comment=Param('Comment');
  Error('Unable to save your comments','your comment is empty')
    unless defined($comment) && ($comment =~ /\S/);
  Error('Unable to save your comments','your comment is too long')
    if length($comment) > $MaxCommentLength;
  umask(002);
  $filename=$DocumentRoot . $DocumentDirectory . '/comments/' .
    RandomToken() . '.txt';
  open(my $fh,'>',$filename) || Error('Unable to save your comments');
  print $fh "Address: ", $q->remote_addr(), "\n" if $q->remote_addr();
  print $fh "Ident: ", $q->remote_ident(), "\n" if $q->remote_ident();
  print $fh "User: ", $q->remote_user(), "\n" if $q->remote_user();
  print $fh "Name: ", $q->user_name(), "\n" if $q->user_name();
  print $fh "Agent: ", $q->user_agent(), "\n" if $q->user_agent();
  print $fh "Time: ", scalar(localtime), "\n";
  print $fh "Comment:\n\n", $comment, "\n";
  close($fh);
  #
  # Show comments.
  #
  Header("ImageMagick Studio Comment Form");
  print <<XXX;
<div class="card shadow-sm mb-4">
  <div class="card-body p-4">
    <h1 class="h5 fw-bold mb-3">Comment Received</h1>
    <div class="p-3 bg-body-tertiary rounded mb-3 border">
      <pre class="mb-0 overflow-auto" style="max-height: 50vh;"><code>@{[ EscapeHTML($comment) ]}</code></pre>
    </div>
    <div class="alert alert-info border-0 mb-0">An administrator will review your comment soon. Thank you!</div>
  </div>
</div>
XXX
  ;
  Trailer(1);
}

#
# Comment form.
#
sub CommentForm
{
  #
  # Display Comment form.
  #
  Header("ImageMagick Studio Comment Form");
  print <<XXX;
<div class="card shadow-sm mb-4">
  <div class="card-body p-4">
    <h1 class="h5 fw-bold mb-2">Send Feedback</h1>
    <p class="text-secondary mb-0">If you have comments or problems with <code>ImageMagick Studio</code>, submit your details below. Include a valid email address if you require a response.</p>
  </div>
</div>
XXX
  ;
  $q->delete('Comment');
  print $q->start_form(-method=>'POST');
  print $q->hidden(-name=>'CacheID'), "\n";
  print $q->hidden(-name=>'SessionID'), "\n";
  print $q->hidden(-name=>'Path'), "\n";
  print $q->hidden(-name=>'ToolType'), "\n";
  print $q->hidden(-name=>'Name'), "\n";
  print $q->hidden(-name=>'Magick'), "\n";

  print "<div class=\"card shadow-sm mb-4\">\n";
  print "<div class=\"card-body p-4\">\n";
  print "<div class=\"form-floating mb-3\">\n";
  print $q->textarea(-class=>'form-control',-id=>'Comment',-name=>'Comment',-columns=>50,-rows=>10,-placeholder=>'Comment',-style=>'height: 180px;'), "\n";
  print "<label for=\"Comment\">Your Comment</label>\n";
  print "</div>\n";

  print SubmitRow('send');
  print "</div>\n";
  print "</div>\n";
  print $q->end_form, "\n";
  Trailer(undef);
}

#
# Compare image.
#
sub Compare
{
  my($channel, $compare, $difference_image, $fuzz, $image, $metric, $path,
    $status);

  #
  # Read image.
  #
  $path=WorkPath(1);
  $image=Image::Magick->new;
  $status=$image->Read("$path/MagickStudio.mpc");
  Error($status,Param('Name')) if $#$image < 0;
  #
  # Read compare image.
  #
  $compare=ReadOperandImage('Compare','compare');
  Error('Image width or height differ',Param('Name'))
    if ($image->Get('width') != $compare->Get('width')) ||
       ($image->Get('height') != $compare->Get('height'));
  #
  # Compare image.
  #
  $channel=Param('ChannelType');
  $metric=Param('MetricType');
  $fuzz='0.0';
  $fuzz=Param('Fuzz') if Param('Fuzz');
  $difference_image=$image->Compare(image=>$compare,metric=>$metric,
    channel=>$channel,fuzz=>$fuzz);
  Error($difference_image,Param('Name')) if !ref($difference_image);
  $image=$difference_image;
  #
  # Write image.
  #
  CreateWorkDirectory(1);
  Header(GetTitle($image));
  $status=$image->Write(filename=>'MagickStudio.mpc');
  Error($status,Param('Name')) if "$status";
  ViewForm($image);
}

#
# Compare image form.
#
sub CompareForm
{
  my($action);

  #
  # Compare image form.
  #
  Header(GetTitle(undef));
  print <<XXX;
<div class="card shadow-sm border-0 mb-4">
  <div class="card-body p-4">
    <h1 class="h5 fw-bold mb-2">Compare Images</h1>
    <p class="text-secondary mb-0">To <a href="$DocumentDirectory/Compare.html" target="help" class="text-decoration-none">compare</a> images, select a local file or enter a remote URL. Choose parameters and click <strong>Compare</strong>.</p>
  </div>
</div>
XXX
  ;
  $action=$q->script_name() . "?CacheID=" . Param('CacheID') .
    ";Action=compare";
  print $q->start_multipart_form(-action=>$action,-method=>'POST');
  print $q->hidden(-name=>'SessionID'), "\n";
  print $q->hidden(-name=>'Path'), "\n";
  print $q->hidden(-name=>'ToolType'), "\n";
  print $q->hidden(-name=>'Name'), "\n";
  print $q->hidden(-name=>'Magick'), "\n";
  
  print "<div class=\"card shadow-sm border-0 mb-4\">\n";
  print "<div class=\"card-body p-4\">\n";
  print "<div class=\"mb-3\">\n";
  print "<label for=\"CompareFile\" class=\"form-label fw-bold\"><a href=\"$DocumentDirectory/Filename.html\" target=\"help\" class=\"text-decoration-none\">Filename</a></label>\n";
  print $q->filefield(-class=>'form-control',-id=>'CompareFile',-name=>'CompareFile',-size=>50,-maxlength=>1024), "\n";
  print "</div>\n";

  print "<div class=\"form-floating mb-3\">\n";
  print $q->textfield(-class=>'form-control',-id=>'CompareURL',-name=>'CompareURL',-size=>50,-placeholder=>'URL'), "\n";
  print "<label for=\"CompareURL\"><a href=\"$DocumentDirectory/URL.html\" target=\"help\" class=\"text-decoration-none\">URL</a></label>\n";
  print "</div>\n";

  print SubmitRow('compare');
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"card shadow-sm border-0 mb-4\">\n";
  print "<div class=\"card-header bg-body-tertiary fw-bold border-0 py-3 px-4\">Compare Properties</div>\n";
  print "<div class=\"card-body p-4\">\n";
  print "<div class=\"row g-3 mb-3\">\n";
  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Fuzz',-name=>'Fuzz',-size=>25,-value=>'0%',-placeholder=>'Fuzz'), "\n";
  print "<label for=\"Fuzz\"><a href=\"$DocumentDirectory/Fuzz.html\" target=\"help\" class=\"text-decoration-none\">Fuzz</a></label>\n";
  print "</div>\n";
  print "</div>\n";

  my @types=OptionList('metric');
  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'MetricType',-name=>'MetricType',-values=>[@types],-default=>'NCC'), "\n";
  print "<label for=\"MetricType\"><a href=\"$DocumentDirectory/Compare.html\" target=\"help\" class=\"text-decoration-none\">Metric</a></label>\n";
  print "</div>\n";
  print "</div>\n";

  my @channels=OptionList('channel');
  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'ChannelType',-name=>'ChannelType',-values=>[@channels],-default=>'Default'), "\n";
  print "<label for=\"ChannelType\"><a href=\"$DocumentDirectory/Channel.html\" target=\"help\" class=\"text-decoration-none\">Channel Type</a></label>\n";
  print "</div>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"form-check mt-3\">\n";
  print $q->checkbox(-class=>'form-check-input',-name=>'Clipboard',-label=>' Use clipboard image as source for compare.'), "\n";
  print "</div>\n";
  print "</div>\n";
  print "</div>\n";
  print SubmitRow('compare','mb-4');
  print $q->end_form, "\n";
  Trailer(1);
}

#
# Composite image.
#
sub Composite
{
  my(%blend, $color, $compose, $composite, $gravity, $geometry, $i, $image,
     $path, $rotate, $slice, $status, $tile);

  #
  # Read image.
  #
  $path=WorkPath(1);
  $image=Image::Magick->new;
  $status=$image->Read("$path/MagickStudio.mpc");
  Error($status,Param('Name')) if $#$image < 0;
  #
  # Read composite image.
  #
  $composite=ReadOperandImage('Composite','composite');
  #
  # Composite image.
  #
  if (($#$image == 0) && ($#$composite > 0))
    {
      my($delay);

      #
      # Composite an animation on a background image.
      #
      $i=$#$composite-$#$image+1;
      $image=$image->Morph(frames=>$i);
      for ($i=0; $image->[$i]; $i++)
      {
        $delay=$composite->[$i]->Get('delay');
        $image->[$i]->Set(delay=>$delay) if $delay;
      }
    }
  $color='none';
  $color=Param('BackgroundColor') if Param('BackgroundColor');
  $compose=Param('ComposeType');
  $geometry='+0+0';
  $geometry=Param('Geometry') if Param('Geometry');
  $gravity='Undefined';
  $gravity=Param('Gravity') if Param('Gravity');
  $rotate=0.0;
  $rotate=Param('Rotate') if Param('Rotate');
  $tile=0;
  $tile=Param('Tile') eq 'on' if Param('Tile');
  #
  # A blend of zero (the form default) means the compose method's own default.
  #
  %blend=(blend=>Param('Blend')) if Param('Blend') =~ /[1-9]/;
  for ($i=0; $image->[$i]; $i++)
  {
    $slice=$composite->[$i % ($#$composite+1)];
    $status=$slice->Resize(width=>$image->[$i]->Get('width'),
      height=>$image->[$i]->Get('height')) if Param('Resize') eq 'on';
    $status=$image->[$i]->Composite(compose=>$compose,image=>$slice,
      gravity=>$gravity,geometry=>$geometry,rotate=>$rotate,color=>$color,
      tile=>$tile,%blend);
    Error($status,Param('Name')) if "$status";
  }
  #
  # Write image.
  #
  CreateWorkDirectory(1);
  Header(GetTitle($image));
  $status=$image->Write(filename=>'MagickStudio.mpc');
  Error($status,Param('Name')) if "$status";
  ViewForm($image);
}

#
# Composite image form.
#
sub CompositeForm
{
  my($action);

  #
  # Composite image form.
  #
  Header(GetTitle(undef));
  print <<XXX;
<div class="card shadow-sm border-0 mb-4">
  <div class="card-body p-4">
    <h1 class="h5 fw-bold mb-2">Composite Image</h1>
    <p class="text-secondary mb-0">To <a href="$DocumentDirectory/Composite.html" target="help" class="text-decoration-none">composite</a> images, upload a file or specify a remote URL. Select placement and composition parameters, then press <strong>Composite</strong>.</p>
  </div>
</div>
XXX
  ;
  $action=$q->script_name() . "?CacheID=" . Param('CacheID') .
    ";Action=composite";
  print $q->start_multipart_form(-action=>$action,-method=>'POST');
  print $q->hidden(-name=>'SessionID'), "\n";
  print $q->hidden(-name=>'Path'), "\n";
  print $q->hidden(-name=>'ToolType'), "\n";
  print $q->hidden(-name=>'Name'), "\n";
  print $q->hidden(-name=>'Magick'), "\n";
  
  print "<div class=\"card shadow-sm border-0 mb-4\">\n";
  print "<div class=\"card-body p-4\">\n";
  print "<div class=\"mb-3\">\n";
  print "<label for=\"CompositeFile\" class=\"form-label fw-bold\"><a href=\"$DocumentDirectory/Filename.html\" target=\"help\" class=\"text-decoration-none\">Filename</a></label>\n";
  print $q->filefield(-class=>'form-control',-id=>'CompositeFile',-name=>'CompositeFile',-size=>50,-maxlength=>1024), "\n";
  print "</div>\n";

  print "<div class=\"form-floating mb-3\">\n";
  print $q->textfield(-class=>'form-control',-id=>'CompositeURL',-name=>'CompositeURL',-size=>50,-placeholder=>'URL'), "\n";
  print "<label for=\"CompositeURL\"><a href=\"$DocumentDirectory/URL.html\" target=\"help\" class=\"text-decoration-none\">URL</a></label>\n";
  print "</div>\n";

  print "<div class=\"row g-3 mb-3\">\n";
  print "<div class=\"col-md-6\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Geometry',-name=>'Geometry',-size=>25,-value=>'+0+0',-placeholder=>'Offset'), "\n";
  print "<label for=\"Geometry\">Offset</label>\n";
  print "</div>\n";
  print "</div>\n";

  my @types=OptionList('gravity');
  print "<div class=\"col-md-6\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'Gravity',-name=>'Gravity',-values=>[@types],-default=>'Center'), "\n";
  print "<label for=\"Gravity\">Gravity</label>\n";
  print "</div>\n";
  print "</div>\n";
  print "</div>\n";

  print SubmitRow('composite');
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"card shadow-sm border-0 mb-4\">\n";
  print "<div class=\"card-header bg-body-tertiary fw-bold border-0 py-3 px-4\">Composite Properties</div>\n";
  print "<div class=\"card-body p-4\">\n";
  print "<div class=\"row g-3 mb-3\">\n";
  print "<div class=\"col-md-6\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Blend',-name=>'Blend',-size=>25,-value=>'0%',-placeholder=>'Blend'), "\n";
  print "<label for=\"Blend\">Blend</label>\n";
  print "</div>\n";
  print "</div>\n";

  my @compose_types=OptionList('compose');
  print "<div class=\"col-md-6\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'ComposeType',-name=>'ComposeType',-values=>[@compose_types],-default=>'SrcOver'), "\n";
  print "<label for=\"ComposeType\">Compose</label>\n";
  print "</div>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"row g-3 mb-3\">\n";
  print "<div class=\"col-md-6\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Rotate',-name=>'Rotate',-size=>25,-value=>'0.0',-placeholder=>'Rotate'), "\n";
  print "<label for=\"Rotate\">Rotate</label>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"col-md-6\">\n";
  print ColorField('BackgroundColor','none','Background Color');
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"mt-3\">\n";
  print "<h6 class=\"fw-bold mb-3\">Miscellaneous options</h6>\n";
  print "<div class=\"form-check mb-2\">\n";
  print $q->checkbox(-class=>'form-check-input',-name=>'Tile',-label=>' Tile across and down the image canvas.'), "\n";
  print "</div>\n";
  print "<div class=\"form-check mb-2\">\n";
  print $q->checkbox(-class=>'form-check-input',-name=>'Resize',-label=>' Resize to fit.'), "\n";
  print "</div>\n";
  print "<div class=\"form-check\">\n";
  print $q->checkbox(-class=>'form-check-input',-name=>'Clipboard',-label=>' Use clipboard image as source for composite.'), "\n";
  print "</div>\n";
  print "</div>\n";

  print "</div>\n";
  print "</div>\n";
  print SubmitRow('composite','mb-4');
  print $q->end_form, "\n";
  Trailer(1);
}

#
# Create a temporary work area for image files.
#
sub CreateWorkDirectory
{
  my($check) = @_;

  my($path);

#  CheckStudioHours();
  CheckStudioStatus() if $check;
  umask(002);
  $path=$DocumentRoot . $DocumentDirectory . '/workarea/' . RandomToken();
  mkdir($path,0775) || Error('Unable to create a work directory');
  chdir($path) || Error('Your image has expired',Param('Name'));
  $ENV{TMPDIR}=$path;
  $q->param(-name=>'Path',-value=>$path);
}

#
# Decorate image.
#
sub Decorate
{
  my($color, $compose, $geometry, $image, $path, $status);

  #
  # Read image.
  #
  $path=WorkPath(1);
  $image=Image::Magick->new;
  $status=$image->Read("$path/MagickStudio.mpc");
  Error($status,Param('Name')) if $#$image < 0;
  #
  # Decorate image.
  #
  $compose=Param('ComposeType');
  $image->Set(compose=>$compose);
  $geometry='+0+0';
  $geometry=Param('Geometry') if Param('Geometry');
  CheckImageArea($geometry,$image);
  $color='none';
  $color=Param('Color') if Param('Color');
  $status=$image->Border(geometry=>$geometry,bordercolor=>$color,
    compose=>$compose) if Param('Option') eq 'border *';
  $status=$image->Frame(geometry=>$geometry,fill=>$color,compose=>$compose)
    if Param('Option') eq 'frame *';
  $status=$image->Raise(geometry=>$geometry,raise=>'true')
    if Param('Option') eq 'raise *';
  $status=$image->Raise(geometry=>$geometry,raise=>'False')
    if Param('Option') eq 'sunken *';
  Error($status,Param('Name')) if "$status";
  #
  # Write image.
  #
  CreateWorkDirectory(1);
  Header(GetTitle($image));
  $status=$image->Write(filename=>'MagickStudio.mpc');
  Error($status,Param('Name')) if "$status";
  ViewForm($image);
}

#
# Decorate image form.
#
sub DecorateForm
{
  my @OptionTypes=
  [
    'border *',
    'frame *',
    'raise *',
    'sunken *'
  ];

  #
  # Display Decorate form.
  #
  Header(GetTitle(undef));
  print <<XXX;
<div class="card shadow-sm border-0 mb-4">
  <div class="card-body p-4">
    <h1 class="h5 fw-bold mb-2">Decorate Image</h1>
    <p class="text-secondary mb-0">To <a href="$DocumentDirectory/Decorate.html" target="help" class="text-decoration-none">decorate</a> your image with a border or frame, configure parameters below and press <strong>Decorate</strong>.</p>
  </div>
</div>
XXX
  ;
  print $q->start_form(-method=>'POST');
  print $q->hidden(-name=>'CacheID'), "\n";
  print $q->hidden(-name=>'SessionID'), "\n";
  print $q->hidden(-name=>'Path'), "\n";
  print $q->hidden(-name=>'ToolType'), "\n";
  print $q->hidden(-name=>'Name'), "\n";
  print $q->hidden(-name=>'Magick'), "\n";
  
  print "<div class=\"card shadow-sm border-0 mb-4\">\n";
  print "<div class=\"card-body p-4\">\n";
  print "<div class=\"row g-3 mb-3\">\n";
  print "<div class=\"col-md-6\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Geometry',-name=>'Geometry',-size=>25,-value=>'15x15+3+3',-placeholder=>'Decoration Geometry'), "\n";
  print "<label for=\"Geometry\">Decoration Geometry</label>\n";
  print "<div class=\"form-text\" id=\"Geometry-hint\" aria-live=\"polite\"></div>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"col-md-6\">\n";
  print ColorField('Color','gray','Color');
  print "</div>\n";
  print "</div>\n";

  print ChoiceGroup(type=>'radio',name=>'Option',label=>"Choose Decoration",
    values=>$OptionTypes[0],default=>'frame *',target=>'Geometry',hints=>\%DecorateHints);

  print SubmitRow('decorate');
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"card shadow-sm border-0 mb-4\">\n";
  print "<div class=\"card-header bg-body-tertiary fw-bold border-0 py-3 px-4\">Decorate Properties</div>\n";
  print "<div class=\"card-body p-4\">\n";
  my @types=OptionList('compose');
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'ComposeType',-name=>'ComposeType',-values=>[@types],-default=>'SrcOver'), "\n";
  print "<label for=\"ComposeType\">Compose</label>\n";
  print "</div>\n";
  print "</div>\n";
  print "</div>\n";
  print SubmitRow('decorate','mb-4');
  print $q->end_form, "\n";
  Trailer(1);
}

#
# Download the image in the same or differing image format.
#
sub Download
{
  my($basename, $coalesce, $format, $height, $hostname, $i, $image, $montage,
     $path, $prefix, $size, $status, $url, $username, $value, $width, $x, $y);

  #
  # Read image.
  #
  $path=WorkPath(1);
  $image=Image::Magick->new;
  $status=$image->Read("$path/MagickStudio.mpc");
  Error($status,Param('Name')) if $#$image < 0;
  #
  # Write image.
  #
  CreateWorkDirectory(undef);
  Header(GetTitle($image));
  $status=$image->Write(filename=>'MagickStudio.mpc');
  Error($status,Param('Name')) if "$status";
  #
  # Convert the image to the selected format.
  #
  $image->Set(page=>'0x0+0+0') if Param('Repage') eq 'on';
  $image->Strip() if Param('Strip') eq 'on';
  $value=Param('Type');
  $image->Set(type=>$value) if $value ne 'Implicit';
  $value=Param('Channel');
  $image->Separate($value) unless $value eq 'All';
  $image->Set(font=>$DefaultFont);
  $value=Param('Compress');
  $image->Set(compression=>$value) if $value ne 'Default';
  $value=Param('Page'); $value=~s/ //g;
  $image->Set(page=>$value) if length($value) > 0;
  $value=Param('Delay');
  $image->Set(delay=>$value) if length($value) > 0;
  $value=Param('Depth');
  $image->Set(depth=>$value) if length($value) > 0;
  $value=Param('Dispose');
  $image->Set(dispose=>$value) unless $value eq 'Undefined';
  $value=Param('Loop');
  $image->Set(loop=>$value) if length($value) > 0;
  $value=Param('Quality');
  $image->Set(quality=>$value) if length($value) > 0;
  $value=Param('Interlace');
  $image->Set(interlace=>$value);
  $value=Param('Preview');
  $image->Set(preview=>$value);
  $image->Set(pointsize=>10);
  $image->Set(adjoin=>1);
  $image->Set(adjoin=>0) if Param('Option') eq 'single file';
  $image->Set(colorspace=>'CMYK') if
    Param('CMYK') && (Param('CMYK') eq 'on');
  $value=Param('Alpha');
  $image->Set(alpha=>$value) unless $value eq 'Undefined';
  $value=SafeText(Param('Comment'));
  $image->Comment($value) if length($value) > 0;
  if (Param('Option') eq 'append')
    {
      my($append_image);

      $value='True';
      $value='False' if Param('Stack') eq 'on';
      $append_image=$image->Append(stack=>$value);
      if (ref($append_image))
        {
          #
          # Append the image sequence.
          #
          undef $image;
          $image=$append_image;
        }
    }
  if (Param('Option') eq 'coalesce')
    {
      my($coalesce_image);

      $coalesce_image=$image->Coalesce();
      if (ref($coalesce_image))
        {
          #
          # Coalesce the image sequence.
          #
          undef $image;
          $image=$coalesce_image;
        }
    }
  if (Param('Option') eq 'smush')
    {
      my($offset,$smush_image);

      $offset=Param('Offset');
      $value='True';
      $value='False' if Param('Stack') eq 'on';
      $smush_image=$image->Smush(stack=>$value,offset=>$offset);
      if (ref($smush_image))
        {
          #
          # Smush the image sequence.
          #
          undef $image;
          $image=$smush_image;
        }
    }
  $prefix='';
  $prefix=Param('Option') . ':' if
    (Param('Option') eq 'histogram') || (Param('Option') eq 'preview');
  $basename=Param('Name');
  $format='png';
  if (length(Param('Passphrase')) > 0)
    {
      my($passphrase);

      $passphrase=Param('Passphrase');
      $image->Encipher($passphrase);
    }
  $coalesce=$image->Coalesce();
  if ($#$coalesce > 0)
    {
      $format='gif';
      $coalesce->Set(loop=>0,delay=>800) if $coalesce->Get('iterations') == 1;
      $image=$coalesce if Param('Coalesce') eq 'on';
    }
  $status=$coalesce->Write("$basename.$format");
  Error($status,Param('Name')) if "$status";
  $format=Param('Magick');
  $format=Param('Format') if Param('Format');
  $format='jpg' if $format =~ /jpeg/;
  $format=CheckWriteFormat($format);
  $image->Set(magick=>$format);
  for ($i=0; $i < scalar(@$image); $i++)
  { $image->[$i]->Set(scene=>$i); }
  if (Param('Option') eq 'clipboard')
    {
      my($clipboard, $filename);

      #
      # Paste file to clipboard.
      #
      $filename=$DocumentRoot . $DocumentDirectory . '/clipboard/' .
        Param('SessionID');
      $status=$image->Write(filename=>"$filename.mpc");
      Error($status,Param('Name')) if "$status";
      $clipboard=$image->Clone();
      $clipboard->Resize($IconSize);
      $status=$clipboard->Write("$filename.gif");
      Error($status,Param('Name')) if "$status";
    }
  if ($#$image > 0)
    {
      $status=$image->Write(filename=>"$prefix$basename.$format",adjoin=>1);
      Error($status,Param('Name')) if "$status";
      $status=$image->Write(filename=>'Animate.gif',adjoin=>1);
      Error($status,Param('Name')) if "$status";
    }
  if ((Param('Option') ne 'single file') || ($#$image == 0))
    {
      $status=$image->Write("$prefix$basename.$format");
      Error($status,Param('Name')) if "$status";
    }
  else
    {
      my($filename);

      $filename="$prefix$basename" . '%d.' . "$format";
      $status=$image->Write(filename=>$filename);
      Error($status,Param('Name')) if "$status";
    }
  if ((Param('Option') eq 'histogram') ||
      (Param('Option') eq 'preview'))
    {
      undef @$image;
      $status=$image->Read("$basename.$format");
      Error($status,Param('Name')) if $#$image < 0;
      $status=$image->Write("$basename.$format");
      Error($status,Param('Name')) if "$status";
    }
  #
  # Label image.
  #
  for ($i=0; $i < scalar(@$image); $i++)
  {
    $image->[$i]->Label($image->[$i]->Get('filename'));
    next if $i == 0;
    $image->[$i]->Label($image->[$i]->Get('scene')) if
      $image->[0]->Get('filename') eq $image->[$i]->Get('filename');
  }
  $montage=$image->Montage(background=>'#efefef',borderwidth=>0,
    geometry=>'120x120+2+2>',gravity=>'Center',font=>$DefaultFont,
    fill=>'black',transparent=>'#efefef');
  Error($montage,Param('Name')) if !ref($montage);
  $montage->Set(page=>'0x0+0+0');
  $status=$montage->Write('MagickStudio.gif');
  Error($status,Param('Name')) if "$status";
  #
  # Display images to the user.
  #
  $url=substr(Param('Path'),length($DocumentRoot));
  print <<XXX;
<div class="card shadow-sm border-0 mb-4">
  <div class="card-body p-4 text-center">
    <h1 class="h5 fw-bold mb-3">Converted Image</h1>
    <p class="text-secondary mb-3">Your image is ready. Use the button below to save it, or click a thumbnail to open it in a new tab.</p>
XXX
  ;
  if ($#$image > 0)
    {
      #
      # Display animated image.
      #
      ($width,$height)=$image->Get('width','height');
      print <<XXX;
    <div class="mb-3">
      <a href="$url/$basename.$format"> <img alt="$basename.$format" src="$url/Animate.gif" width=$width height=$height class="img-fluid rounded border shadow-sm" /></a>
    </div>
XXX
  ;
    }
  ($width,$height)=$montage->Get('width','height');
  print <<XXX;
    <div class="mb-3">
      <img ismap usemap="#Montage" src="$url/MagickStudio.gif" width=$width height=$height class="img-fluid rounded border shadow-sm" />
    </div>
    <map name="Montage">
XXX
  ;
  $montage->Get('montage')=~/(\d+\.*\d*)x(\d+\.*\d*)\+(\d+\.*\d*)\+(\d+\.*\d*)/;
  $width=$1;
  $height=$2;
  $x=$3;
  $y=$4;
  for (split(/\xff/,$montage->Get('directory')))
  {
    print "  <area href=\"$url/$_\"", " shape=rect coords=$x,$y,",
      $x+$width-1, ',', $y+$height-1, " target=\"", rand($timer+$$), "\">\n";
    $x+=$width;
    if ($x >= $montage->Get('width'))
      {
        $x=0;
        $y+=$height;
      }
  }
  $hostname=$q->server_name();
  print <<XXX;
    </map>
XXX
  ;
  if (Param('Option') eq 'clipboard') {
    print '<p class="text-muted small fst-italic mt-2 mb-0">* This image was saved to the ImageMagick Studio clipboard.</p>';
  }
  {
    my(@files, %listed);

    #
    # Offer a button for each file that was written.
    #
    if ((Param('Option') ne 'single file') || ($#$image == 0))
      { @files=("$basename.$format"); }
    else
      {
        @files=grep { /^[A-Za-z0-9_.-]+\z/ && !$listed{$_}++ }
          split(/\xff/,$montage->Get('directory'));
      }
    if (@files && (scalar(@files) <= 12))
      {
        print "<div class=\"d-flex flex-wrap justify-content-center gap-2 mt-3\">\n";
        print "<a class=\"btn btn-success fw-semibold px-4\" href=\"$url/$_\" download=\"$_\">Download $_</a>\n"
          for @files;
        print "</div>\n";
      }
  }
  print "</div></div>\n";
  #
  # Image upload form.
  #
  RestoreQueryState(Param('SessionID'),Param('Path'),'FileTransfer');
  #
  # The saved state may describe an earlier conversion: transfer this one.
  #
  $q->param(-name=>'Name',-value=>$basename);
  $q->param(-name=>'Magick',-value=>$format);
  print $q->start_form(-method=>'POST');
  print $q->hidden(-name=>'CacheID'), "\n";
  print $q->hidden(-name=>'SessionID'), "\n";
  print $q->hidden(-name=>'Path'), "\n";
  print $q->hidden(-name=>'ToolType'), "\n";
  print $q->hidden(-name=>'Name'), "\n";
  print $q->hidden(-name=>'Magick'), "\n";
  print $q->hidden(-name=>'Action',-class=>'btn btn-primary',-value=>'upload'), "\n";
  
  print "<details class=\"card shadow-sm border-0 mb-4 ms-advanced\">\n";
  print "<summary class=\"card-header bg-body-tertiary fw-bold border-0 py-3 px-4\">Send to an FTP Server</summary>\n";
  print "<div class=\"card-body p-4\">\n";
  print "<p class=\"text-secondary mb-4\">Optionally transfer the converted image straight to an FTP server you have an account on.</p>\n";
  $hostname=GetHostname($q->remote_host());
  $username='anonymous';
  $username=$q->remote_user() if $q->remote_user();

  print "<div class=\"row g-3 mb-3\">\n";
  print "<div class=\"col-md-6\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Hostname',-name=>'Hostname',-size=>50,-value=>$hostname,-placeholder=>'FTP Hostname'), "\n";
  print "<label for=\"Hostname\"><a href=\"$DocumentDirectory/Upload.html\" target=\"help\" class=\"text-decoration-none\">FTP Server Name</a></label>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"col-md-6\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Username',-name=>'Username',-size=>25,-value=>$username,-placeholder=>'Account Name'), "\n";
  print "<label for=\"Username\"><a href=\"$DocumentDirectory/Upload.html\" target=\"help\" class=\"text-decoration-none\">Account Name</a></label>\n";
  print "</div>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"row g-3 mb-3\">\n";
  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->password_field(-class=>'form-control',-id=>'Password',-name=>'Password',-size=>25,-placeholder=>'Password'), "\n";
  print "<label for=\"Password\"><a href=\"$DocumentDirectory/Upload.html\" target=\"help\" class=\"text-decoration-none\">Password</a></label>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Directory',-name=>'Directory',-size=>50,-placeholder=>'Directory'), "\n";
  print "<label for=\"Directory\"><a href=\"$DocumentDirectory/Upload.html\" target=\"help\" class=\"text-decoration-none\">Upload Directory</a></label>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Filename',-name=>'Filename',-size=>50,-value=>"$basename.$format",-placeholder=>'Filename'), "\n";
  print "<label for=\"Filename\"><a href=\"$DocumentDirectory/Upload.html\" target=\"help\" class=\"text-decoration-none\">Filename</a></label>\n";
  print "</div>\n";
  print "</div>\n";
  print "</div>\n";

  print SubmitRow('upload');

  print "</div>\n";
  print "</details>\n";
  print $q->end_form, "\n";
  Trailer(undef);
}

#
# Download image form.
#
sub DownloadForm
{
  my($format, @formats, $image, @OptionTypes, $path, $status);

  @OptionTypes=
  [
    'append',
    'clipboard',
    'coalesce',
    'histogram',
    'multi-frame file',
    'preview',
    'single file',
    'smush'
  ];

  #
  # Read image.
  #
  $path=WorkPath(1);
  $image=Image::Magick->new;
  $status=$image->Read("$path/MagickStudio.mpc");
  Error($status,Param('Name')) if $#$image < 0;
  #
  # Display Download form.
  #
  Header(GetTitle($image));
  print <<XXX;
<div class="card shadow-sm border-0 mb-4">
  <div class="card-body p-4">
    <h1 class="h5 fw-bold mb-2">Download Image</h1>
    <p class="text-secondary mb-0">Select an <a href="$DocumentDirectory/Output.html" target="help" class="text-decoration-none">output</a> format and configure attributes. Press <strong>Convert</strong> to convert and download the file.</p>
  </div>
</div>
XXX
  ;
  print $q->start_form(-method=>'POST');
  print $q->hidden(-name=>'CacheID'), "\n";
  print $q->hidden(-name=>'SessionID'), "\n";
  print $q->hidden(-name=>'Path'), "\n";
  print $q->hidden(-name=>'ToolType'), "\n";
  print $q->hidden(-name=>'Name'), "\n";
  print $q->hidden(-name=>'Magick'), "\n";
  print $q->hidden(-name=>'Action',-class=>'btn btn-primary',-value=>'output'), "\n";
  
  print "<div class=\"card shadow-sm border-0 mb-4\">\n";
  print "<div class=\"card-body p-4\">\n";
  $format=Param('Magick');
  @formats=grep { !$UnsafeFormats{lc($_)} } FormatList();
  print "<div class=\"mb-4\">\n";
  print "<label for=\"Format\" class=\"form-label fw-bold\"><a href=\"$DocumentDirectory/Format.html\" target=\"help\" class=\"ms-help\">Format</a></label>\n";
  print "<input type=\"search\" class=\"form-control mb-2\" placeholder=\"Type to filter formats, e.g. png\" aria-label=\"Filter formats\" data-filter-for=\"Format\" autocomplete=\"off\" />\n";
  print $q->scrolling_list(-class=>'form-select',-id=>'Format',-name=>'Format',-values=>[@formats],-size=>8,-default=>$format), "\n";
  print "<div class=\"form-text\">Leave the selection as it is to keep the current format.</div>\n";
  print "</div>\n";

  print ChoiceGroup(type=>'radio',name=>'Option',label=>"<a href=\"$DocumentDirectory/Storage.html\" target=\"help\" class=\"text-decoration-none\">Storage Type</a>",
    values=>$OptionTypes[0],default=>'multi-frame file');

  print SubmitRow('output');
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"card shadow-sm border-0 mb-4\">\n";
  print "<div class=\"card-header bg-body-tertiary fw-bold border-0 py-3 px-4\">Download Properties</div>\n";
  print "<div class=\"card-body p-4\">\n";
  
  my @type_opts=OptionList('type');
  my @compress_opts=OptionList('compress');
  my @channels=OptionList('channel');
  my @alpha_opts=OptionList('Alpha');

  print "<div class=\"row g-3 mb-3\">\n";
  print "<div class=\"col-md-3\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'Type',-name=>'Type',-values=>[@type_opts]), "\n";
  print "<label for=\"Type\">Image Type</label>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"col-md-3\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'Compress',-name=>'Compress',-values=>[@compress_opts]), "\n";
  print "<label for=\"Compress\">Compress</label>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"col-md-3\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'Channel',-name=>'Channel',-values=>[@channels],-default=>'All'), "\n";
  print "<label for=\"Channel\"><a href=\"$DocumentDirectory/Channel.html\" target=\"help\" class=\"text-decoration-none\">Channel</a></label>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"col-md-3\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'Alpha',-name=>'Alpha',-values=>[@alpha_opts],-default=>'Undefined'), "\n";
  print "<label for=\"Alpha\">Alpha</label>\n";
  print "</div>\n";
  print "</div>\n";
  print "</div>\n";

  my @dispose_opts=OptionList('dispose');
  my @interlace_opts=OptionList('interlace');
  my @preview_opts=OptionList('preview');

  print "<div class=\"row g-3 mb-3\">\n";
  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'Dispose',-name=>'Dispose',-values=>[@dispose_opts],-default=>'Undefined'), "\n";
  print "<label for=\"Dispose\">Dispose</label>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'Interlace',-name=>'Interlace',-values=>[@interlace_opts],-default=>'None'), "\n";
  print "<label for=\"Interlace\"><a href=\"$DocumentDirectory/Interlace.html\" target=\"help\" class=\"text-decoration-none\">Interlace</a></label>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'Preview',-name=>'Preview',-values=>[@preview_opts]), "\n";
  print "<label for=\"Preview\">Preview</label>\n";
  print "</div>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"row g-3 mb-3\">\n";
  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Delay',-name=>'Delay',-size=>15,-value=>$image->Get('delay'),-placeholder=>'Delay'), "\n";
  print "<label for=\"Delay\"><a href=\"$DocumentDirectory/Delay.html\" target=\"help\" class=\"text-decoration-none\">Delay</a></label>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Loop',-name=>'Loop',-size=>15,-value=>$image->Get('loop'),-placeholder=>'Loop'), "\n";
  print "<label for=\"Loop\"><a href=\"$DocumentDirectory/Loop.html\" target=\"help\" class=\"text-decoration-none\">Loop</a></label>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Quality',-name=>'Quality',-size=>15,-value=>$image->Get('quality'),-placeholder=>'Quality'), "\n";
  print "<label for=\"Quality\"><a href=\"$DocumentDirectory/Quality.html\" target=\"help\" class=\"text-decoration-none\">Quality</a></label>\n";
  print "</div>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"row g-3 mb-3\">\n";
  print "<div class=\"col-md-3\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Depth',-name=>'Depth',-size=>25,-value=>$image->Get('depth'),-placeholder=>'Image Depth'), "\n";
  print "<label for=\"Depth\">Image Depth</label>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"col-md-3\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Offset',-name=>'Offset',-size=>25,-value=>2,-placeholder=>'Smush Offset'), "\n";
  print "<label for=\"Offset\">Smush Offset</label>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"col-md-3\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Page',-name=>'Page',-size=>25,-placeholder=>'Page Geometry'), "\n";
  print "<label for=\"Page\"><a href=\"$DocumentDirectory/Page.html\" target=\"help\" class=\"text-decoration-none\">Page Geometry</a></label>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"col-md-3\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Passphrase',-name=>'Passphrase',-size=>25,-placeholder=>'Passphrase'), "\n";
  print "<label for=\"Passphrase\"><a href=\"https://imagemagick.org/command-line-options/#encipher\" target=\"help\" class=\"text-decoration-none\">Passphrase</a></label>\n";
  print "</div>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"form-floating mb-3\">\n";
  print $q->textarea(-class=>'form-control',-id=>'Comment',-name=>'Comment',-columns=>50,-rows=>3,-value=>$image->Get('comment'),-placeholder=>'Comment',-style=>'height: 80px;'), "\n";
  print "<label for=\"Comment\">Comment</label>\n";
  print "</div>\n";

  print "<div class=\"mt-3\">\n";
  print "<h6 class=\"fw-bold mb-3\">Miscellaneous options</h6>\n";
  print "<div class=\"form-check mb-2\">\n";
  print $q->checkbox(-class=>'form-check-input',-name=>'Repage',-label=>' Reset page geometry.'), "\n";
  print "</div>\n";
  print "<div class=\"form-check mb-2\">\n";
  print $q->checkbox(-class=>'form-check-input',-name=>'Coalesce',-checked=>'true',-label=>' Coalesce multi-frame images.'), "\n";
  print "</div>\n";
  print "<div class=\"form-check mb-2\">\n";
  print $q->checkbox(-class=>'form-check-input',-name=>'Strip',-label=>' Strip image of comments or profiles.'), "\n";
  print "</div>\n";
  print "<div class=\"form-check mb-2\">\n";
  print $q->checkbox(-class=>'form-check-input',-name=>'CMYK',-label=>' Save image as CMYK pixels (JPEG, TIFF, PS, PDF, PSD).'), "\n";
  print "</div>\n";
  print "<div class=\"form-check\">\n";
  print $q->checkbox(-class=>'form-check-input',-name=>'Stack',-label=>' Stack images left-to-right (when storage type is append).'), "\n";
  print "</div>\n";
  print "</div>\n";

  print "</div>\n";
  print "</div>\n";
  print SubmitRow('output','mb-4');
  print $q->end_form, "\n";
  Trailer(undef);
}

#
# Draw image.
#
sub Draw
{
  my($antialias, $fill, $image, $path, $points, $primitive, $rotate, $scale,
    $skew_x, $skew_y, $status, $stroke, $strokewidth, $translate, $x, $y);

  #
  # Read image.
  #
  $path=WorkPath(1);
  $image=Image::Magick->new;
  $status=$image->Read("$path/MagickStudio.mpc");
  Error($status,Param('Name')) if $#$image < 0;
  #
  # Draw image.
  #
  $antialias='false';
  $antialias='true' if Param('Antialias') eq 'on';
  $fill='none';
  $fill=Param('Fill') if Param('Fill');
  $points='+10+10 +60+60';
  $points=Param('Coordinates') if Param('Coordinates');
  $primitive=Param('Primitive');
  $points=CheckDrawPoints($primitive,$points);
  $rotate=0.0;
  $rotate=Param('Rotate') if Param('Rotate');
  $scale='1.0, 1.0';
  $scale=Param('Scale') if Param('Scale');
  $skew_x=0.0;
  $skew_x=Param('SkewX') if Param('SkewX');
  $skew_y=0.0;
  $skew_y=Param('SkewY') if Param('SkewY');
  $stroke='none';
  $stroke=Param('Stroke') if Param('Stroke');
  $strokewidth=1;
  $strokewidth=Param('StrokeWidth') if Param('StrokeWidth');
  $translate='0.0, 0.0';
  $translate=Param('Translate') if Param('Translate');
  $x=0;
  $y=0;
  ($x,$y)=split(/[ ,]+/,Param('Translate')) if Param('Translate');
  if (!Param('Tile') || (Param('Tile') ne 'on'))
    {
      $status=$image->Draw(primitive=>$primitive,fill=>$fill,stroke=>$stroke,
        strokewidth=>$strokewidth,points=>$points,x=>$x,y=>$y,
        translate=>$translate,scale=>$scale,rotate=>$rotate,skewX=>$skew_x,
        skewY=>$skew_y,antialias=>$antialias);
    }
  else
    {
      my($filename, $tile);

      $filename=$DocumentRoot . $DocumentDirectory . '/clipboard/' .
        Param('SessionID') . '.mpc';
      $tile=Image::Magick->new;
      $status=$tile->Read($filename);
      Error($status,Param('Name')) if $#$tile < 0;
      $status=$image->Draw(primitive=>$primitive,fill=>$fill,stroke=>$stroke,
        strokewidth=>$strokewidth,tile=>$tile,points=>$points,x=>$x,y=>$y,
        translate=>$translate,scale=>$scale,rotate=>$rotate,skewX=>$skew_x,
        skewY=>$skew_y,antialias=>$antialias);
    }
  Error($status,Param('Name')) if "$status";
  #
  # Write image.
  #
  CreateWorkDirectory(1);
  Header(GetTitle($image));
  $status=$image->Write(filename=>'MagickStudio.mpc');
  Error($status,Param('Name')) if "$status";
  ViewForm($image);
}

#
# Draw image form.
#
sub DrawForm
{
  #
  # Display draw form.
  #
  Header(GetTitle(undef));
  print <<XXX;
<div class="card shadow-sm border-0 mb-4">
  <div class="card-body p-4">
    <h1 class="h5 fw-bold mb-2">Draw Vector Graphics</h1>
    <p class="text-secondary mb-0">To <a href="$DocumentDirectory/Draw.html" target="help" class="text-decoration-none">draw</a> on your image, select a primitive, specify coordinates, and press <strong>Draw</strong>.</p>
  </div>
</div>
XXX
  ;
  print $q->start_form(-method=>'POST');
  print $q->hidden(-name=>'CacheID'), "\n";
  print $q->hidden(-name=>'SessionID'), "\n";
  print $q->hidden(-name=>'Path'), "\n";
  print $q->hidden(-name=>'ToolType'), "\n";
  print $q->hidden(-name=>'Name'), "\n";
  print $q->hidden(-name=>'Magick'), "\n";
  
  print "<div class=\"card shadow-sm border-0 mb-4\">\n";
  print "<div class=\"card-body p-4\">\n";
  my @types=DrawPrimitives();
  print "<div class=\"form-floating mb-3\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'Primitive',-name=>'Primitive',-values=>[@types],-default=>'Line'), "\n";
  print "<label for=\"Primitive\">Primitive</label>\n";
  print "</div>\n";

  print "<div class=\"form-floating mb-3\">\n";
  print $q->textarea(-class=>'form-control',-id=>'Coordinates',-name=>'Coordinates',-columns=>50,-rows=>2,-value=>'+10+10  +60+60',-placeholder=>'Coordinates',-style=>'height: 80px;'), "\n";
  print "<label for=\"Coordinates\">Coordinates</label>\n";
  print "</div>\n";

  print SubmitRow('draw');
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"card shadow-sm border-0 mb-4\">\n";
  print "<div class=\"card-header bg-body-tertiary fw-bold border-0 py-3 px-4\">Draw Properties</div>\n";
  print "<div class=\"card-body p-4\">\n";
  print "<div class=\"row g-3 mb-3\">\n";
  print "<div class=\"col-md-4\">\n";
  print ColorField('Fill','white','Fill Color');
  print "</div>\n";

  print "<div class=\"col-md-4\">\n";
  print ColorField('Stroke','none','Stroke Color');
  print "</div>\n";

  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'StrokeWidth',-name=>'StrokeWidth',-value=>'1',-size=>25,-placeholder=>'Stroke Width'), "\n";
  print "<label for=\"StrokeWidth\">Stroke Width</label>\n";
  print "</div>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"row g-3 mb-3\">\n";
  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Translate',-name=>'Translate',-value=>'0.0, 0.0',-size=>25,-placeholder=>'Translate'), "\n";
  print "<label for=\"Translate\">Translate</label>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Scale',-name=>'Scale',-value=>'1.0, 1.0',-size=>25,-placeholder=>'Scale'), "\n";
  print "<label for=\"Scale\">Scale</label>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Rotate',-name=>'Rotate',-value=>'0.0',-size=>25,-placeholder=>'Rotate'), "\n";
  print "<label for=\"Rotate\">Rotate</label>\n";
  print "</div>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"row g-3 mb-3\">\n";
  print "<div class=\"col-md-6\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'SkewX',-name=>'SkewX',-value=>'0.0',-size=>25,-placeholder=>'Skew X'), "\n";
  print "<label for=\"SkewX\">Skew X</label>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"col-md-6\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'SkewY',-name=>'SkewY',-value=>'0.0',-size=>25,-placeholder=>'Skew Y'), "\n";
  print "<label for=\"SkewY\">Skew Y</label>\n";
  print "</div>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"mt-3\">\n";
  print "<h6 class=\"fw-bold mb-3\">Miscellaneous options</h6>\n";
  print "<div class=\"form-check mb-2\">\n";
  print $q->checkbox(-class=>'form-check-input',-name=>'Tile',-label=>' Paint the drawing primitive with the clipboard image.'), "\n";
  print "</div>\n";
  print "<div class=\"form-check\">\n";
  print $q->checkbox(-class=>'form-check-input',-name=>'Antialias',-label=>' Antialias text.',-checked=>'true'), "\n";
  print "</div>\n";
  print "</div>\n";

  print "</div>\n";
  print "</div>\n";
  print SubmitRow('draw','mb-4');
  print $q->end_form, "\n";
  Trailer(1);
}

#
# Effects image.
#
sub Effects
{
  my($channel, $filename, $image, $parameter, $path, $status);

  # Read image.
  #
  $path=WorkPath(1);
  $image=Image::Magick->new;
  $status=$image->Read("$path/MagickStudio.mpc");
  Error($status,Param('Name')) if $#$image < 0;
  #
  # Effects image.
  #
  $parameter=Param('Parameter');
  $channel=Param('Channel');
  $image->Set('virtual-pixel'=>Param('VirtualPixelMethod')) if
    Param('VirtualPixelMethod');
  $image->Set(label=>Param('Label')) if Param('Label');
  $status=$image->AdaptiveBlur(geometry=>"$parameter",channel=>$channel) if
    Param('Option') eq 'adaptive blur *';
  $status=$image->AdaptiveSharpen(geometry=>"$parameter",channel=>$channel) if
    Param('Option') eq 'adaptive sharpen *';
  $status=$image->BilateralBlur(geometry=>"$parameter",channel=>$channel) if
    Param('Option') eq 'bilateral blur *';
  $status=$image->BlackThreshold(threshold=>"$parameter",channel=>$channel) if
    Param('Option') eq 'black threshold *';
  $status=$image->Blur(geometry=>"$parameter",channel=>$channel) if
    Param('Option') eq 'blur *';
  $status=$image->Charcoal("$parameter") if Param('Option') eq
     'charcoal drawing *';
  if (Param('Option') eq 'clut')
    {
      my($channel, $source);

      $channel=Param('Channel');
      $source=Image::Magick->new;
      $filename=$DocumentRoot . $DocumentDirectory . '/clipboard/' .
        Param('SessionID') . '.mpc';
      $status=$source->Read($filename);
      Error($status,Param('Name')) if $#$source < 0;
      if ($channel eq 'All')
        { $status=$image->Clut(image=>$source); }
      else
        { $status=$image->Clut(image=>$source,channel=>$channel); }
    }
  $status=$image->ConnectedComponents("$parameter") if Param('Option') eq
    'connected components *';
  if (Param('Option') eq 'convolve *')
    {
      my(@coefficients);

      @coefficients=split(/[ ,]+/,$parameter);
      $status=$image->Convolve(\@coefficients);
    }
  $status=$image->Despeckle() if Param('Option') eq 'despeckle';
  if (Param('Option') eq 'distort *')
    {
      my(@points, $method);

      @points=split(/[ ,]+/,$parameter);
      $method=Param('DistortType');
      $status=$image->Distort(method=>$method,points=>\@points);
    }
  if (Param('Option') eq 'evaluate *')
    {
      my(@values, $operator);

      @values=split(/[ ,]+/,$parameter);
      $operator=Param('EvaluateType');
      $status=$image->Evaluate(operator=>$operator,value=>\@values);
    }
  if (Param('Option') eq 'function *')
    {
      my(@parameters, $function);

      @parameters=split(/[ ,]+/,$parameter);
      $function=Param('FunctionType');
      $status=$image->Function(function=>$function,parameters=>\@parameters);
    }
  $status=$image->CannyEdge("$parameter") if Param('Option') eq
    'canny edge *';
  $status=$image->Edge("$parameter") if Param('Option') eq 'edge detect *';
  $status=$image->Emboss(geometry=>$parameter) if Param('Option') eq
    'emboss *';
  $status=$image->ForwardFourierTransform("$parameter") if
    Param('Option') eq 'forward Fourier transform';
  if ((Param('Option') eq 'channel F(x) *') || (Param('Option') eq 'F(x) *'))
    {
      my(%arguments, $fx, $method);

      $method=Param('Option') eq 'F(x) *' ? 'Fx' : 'ChannelFx';
      if (Param('Clipboard') eq 'on')
        {
          my($source);

          #
          # The clipboard image follows the image in the sequence, where
          # the expression can refer to it (as v in F(x)).
          #
          $source=Image::Magick->new;
          $filename=$DocumentRoot . $DocumentDirectory . '/clipboard/' .
            Param('SessionID') . '.mpc';
          $status=$source->Read($filename);
          Error($status,Param('Name')) if $#$source < 0;
          push(@$image,@$source);
        }
      %arguments=(expression=>$parameter);
      $arguments{channel}=$channel if length($channel) && ($channel ne 'All');
      $fx=$image->$method(%arguments);
      Error($fx,Param('Name')) if !ref($fx);
      $image=$fx;
    }
  $status=$image->GaussianBlur(geometry=>"$parameter",channel=>$channel) if
    Param('Option') eq 'gaussian blur *';
  if (Param('Option') eq 'hald-clut')
    {
      my($channel, $source);

      $channel=Param('Channel');
      $source=Image::Magick->new;
      $filename=$DocumentRoot . $DocumentDirectory . '/clipboard/' .
        Param('SessionID') . '.mpc';
      $status=$source->Read($filename);
      Error($status,Param('Name')) if $#$source < 0;
      if ($channel eq 'All')
        { $status=$image->HaldClut(image=>$source); }
      else
        { $status=$image->HaldClut(image=>$source,channel=>$channel); }
    }
  if (Param('Option') eq 'guided filter *')
    {
      my(%arguments, $mode);

      #
      # Edge-preserving smoothing with the guided filter of He, Sun, and
      # Tang.  The parameter is radius[xepsilon[xsubsampling]].  The image
      # guides itself unless the clipboard image is selected as the guide.
      #
      Error('The guided filter requires a newer release of ImageMagick',
        Param('Name')) unless HasGuidedFilter();
      Error('Invalid guided filter parameter',
        'expected radius[xepsilon[xsubsampling]], e.g. 8x0.01') unless
        $parameter =~ /^\s*\d+(?:\.\d+)?(?:x\d*\.?\d+(?:e[-+]?\d+)?){0,2}\s*\z/i;
      %arguments=(geometry=>$parameter);
      $arguments{channel}=$channel if length($channel);
      $mode=lc(Param('GuidedFilterMode'));
      $arguments{mode}=$mode if $mode =~ /^(?:channel|gray|color)\z/;
      if (Param('Clipboard') eq 'on')
        {
          my($guide);

          #
          # Read the guide from the clipboard and fit it to the image.
          #
          $guide=Image::Magick->new;
          $filename=$DocumentRoot . $DocumentDirectory . '/clipboard/' .
            Param('SessionID') . '.mpc';
          $status=$guide->Read($filename);
          Error('Unable to apply the guided filter, no clipboard image',
            Param('Name')) if $#$guide < 0;
          if (($guide->Get('width') != $image->Get('width')) ||
              ($guide->Get('height') != $image->Get('height')))
            {
              $status=$guide->Resize(geometry=>$image->Get('width') . 'x' .
                $image->Get('height') . '!');
              Error($status,Param('Name')) if "$status";
            }
          $arguments{guide}=$guide;
        }
      $status=$image->GuidedFilter(%arguments);
    }
  $status=$image->HoughLine("$parameter") if Param('Option') eq
    'hough line *';
  $status=$image->Implode("$parameter") if Param('Option') eq 'implode *';
  $status=$image->Integral() if Param('Option') eq 'integral';
  $status=$image->InverseFourierTransform("$parameter") if
    Param('Option') eq 'inverse Fourier transform';
  $status=$image->Kuwahara(geometry=>"$parameter",channel=>$channel) if
    Param('Option') eq 'kuwahara *';
  $status=$image->MeanShift("$parameter") if Param('Option') eq
    'mean shift *';
  $status=$image->Mode("$parameter") if Param('Option') eq 'mode *';
  if (Param('Option') eq 'morph *')
    {
      my($morph_image);

      if (($#$image+1) == 1)
        {
          #
          # Read clipboard image.
          #
          $filename=$DocumentRoot . $DocumentDirectory . '/clipboard/' .
            Param('SessionID') . '.mpc';
          $status=$image->Read($filename);
          Error($status,Param('Name')) if $#$image < 0;
        }
      Error('Image extent exceeds maximum allowable',Param('Name'))
        if (int($parameter)*$#$image*$image->Get('width')*
            $image->Get('height')) > (1024*$MaxImageExtent);
      $morph_image=$image->Morph(frames=>$parameter);
      if (ref($morph_image))
        {
          #
          # Replace image sequence with morph sequence.
          #
          undef $image;
          $image=$morph_image;
        }
    }
  if (Param('Option') eq 'morphology *')
    {
      my($method);

      $method=Param('MorphologyMethod');
      $status=$image->Morphology(kernel=>$parameter,method=>$method,
        channel=>$channel);
    }
  if (Param('Option') eq 'mosaic')
    {
      my($mosaic_image);

      if (($#$image+1) == 1)
        {
          #
          # Read clipboard image.
          #
          $filename=$DocumentRoot . $DocumentDirectory . '/clipboard/' .
            Param('SessionID') . '.mpc';
          $status=$image->Read($filename);
          Error($status,Param('Name')) if $#$image < 0;
        }
      $mosaic_image=$image->Mosaic();
      if (ref($mosaic_image))
        {
          #
          # Replace image sequence with mosaic sequence.
          #
          undef $image;
          $image=$mosaic_image;
        }
    }
  $status=$image->MotionBlur(geometry=>"$parameter",channel=>$channel) if
    Param('Option') eq 'motion blur *';
  $status=$image->MedianFilter("$parameter") if
    Param('Option') eq 'median filter *';
  $status=$image->OilPaint("$parameter") if Param('Option') eq
    'oil paint *';
  if (Param('Option') eq 'color-matrix *')
    {
      my(@coefficients);

      @coefficients=split(/[ ,]+/,$parameter);
      $status=$image->ColorMatrix(\@coefficients);
    }
  $status=$image->RangeThreshold(geometry=>"$parameter",channel=>$channel) if
    Param('Option') eq 'range threshold *';
  $status=$image->ReduceNoise("$parameter") if Param('Option') eq
    'reduce noise *';
  $status=$image->RotationalBlur(geometry=>"$parameter",channel=>$channel) if
    Param('Option') eq 'rotational blur *';
  $status=$image->SelectiveBlur(geometry=>"$parameter",channel=>$channel) if
    Param('Option') eq 'selective blur *';
  $status=$image->SepiaTone("$parameter") if Param('Option') eq
    'sepia tone *';
  $status=$image->Shade(geometry=>$parameter,gray=>'false')
    if Param('Option') eq 'shade *';
  $status=$image->Shade(geometry=>$parameter,gray=>'true')
    if Param('Option') eq 'gray shade *';
  if (Param('Option') eq 'shadow *')
    {
      my($mosaic_image, $shadow_image);

      #
      # Simulate an image shadow
      #
      $shadow_image=$image->Clone();
      $shadow_image->Set(background=>Param('BackgroundColor'));
      $shadow_image->Shadow("$parameter");
      $shadow_image->Set(background=>'none');
      push(@$shadow_image,@$image);
      $mosaic_image=$shadow_image->Mosaic();
      if (ref($mosaic_image))
        {
          #
          # Replace image sequence with mosaic sequence.
          #
          undef $image;
          $image=$mosaic_image;
        }
    }
  $status=$image->Sharpen(geometry=>"$parameter",channel=>$channel) if
    Param('Option') eq 'sharpen *';
  $status=$image->Sketch("$parameter") if Param('Option') eq 'sketch *';
  $status=$image->Solarize("$parameter") if Param('Option') eq 'solarize *';
  $status=$image->Spread("$parameter") if Param('Option') eq 'spread *';
  if (Param('Option') eq 'stegano *')
    {
      my($clipboard);

      #
      # Read clipboard image.
      #
      $filename=$DocumentRoot . $DocumentDirectory . '/clipboard/' .
        Param('SessionID') . '.mpc';
      $clipboard=Image::Magick->new(size=>"256x256+$parameter");
      $status=$clipboard->Read($filename);
      Error("unable to stegano image, no clipboard image",Param('Name'))
        if $#$clipboard < 0;
      $status=$image->Stegano(image=>$clipboard);
    }
  if (Param('Option') eq 'stereo')
    {
      my($stereo);

      $stereo=$image->Clone();
      $stereo->Roll('+4+4');
      $status=$image->Stereo(image=>$stereo);
    }
  $status=$image->Swirl("$parameter") if Param('Option') eq 'swirl *';
  $status=$image->AdaptiveThreshold("$parameter") if
    Param('Option') eq 'adaptive threshold *';
  $status=$image->AutoThreshold() if Param('Option') eq 'auto-threshold';
  $status=$image->Threshold(threshold=>"$parameter",channel=>$channel) if
    Param('Option') eq 'threshold *';
  $status=$image->Tint(fill=>Param('FillColor'),blend=>$parameter) if
    Param('Option') eq 'tint';
  $status=$image->UnsharpMask(geometry=>"$parameter",channel=>$channel) if
    Param('Option') eq 'unsharp mask *';
  $status=$image->Vignette(geometry=>"$parameter",background=>
    Param('BackgroundColor')) if Param('Option') eq 'vignette *';
  $status=$image->Wave("$parameter") if Param('Option') eq 'wave *';
  $status=$image->WaveletDenoise("$parameter") if
    Param('Option') eq 'wavelet denoise *';
  $status=$image->WhiteThreshold(threshold=>"$parameter",channel=>$channel) if
    Param('Option') eq 'white threshold *';
  Error($status,Param('Name')) if "$status";
  $image->Set(page=>'0x0+0+0') if Param('Repage') eq 'on';
  #
  # Write image.
  #
  CreateWorkDirectory(1);
  Header(GetTitle($image));
  $status=$image->Write(filename=>'MagickStudio.mpc');
  Error($status,Param('Name')) if "$status";
  ViewForm($image);
}

#
# Effects form.
#
sub EffectsForm
{
  my @OptionTypes=
  [
    'adaptive blur *',
    'adaptive sharpen *',
    'adaptive threshold *',
    'auto-threshold',
    'bilateral blur *',
    'black threshold *',
    'blur *',
    'canny edge *',
    'despeckle',
    'edge detect *',
    'emboss *',
    'gaussian blur *',
    'gray shade *',
    'guided filter *',
    'hough line *',
    'kuwahara *',
    'mean shift *',
    'median filter *',
    'mode *',
    'motion blur *',
    'range threshold *',
    'reduce noise *',
    'rotational blur *',
    'selective blur *',
    'shade *',
    'sharpen *',
    'spread *',
    'threshold *',
    'unsharp mask *',
    'white threshold *'
  ];

  #
  # The guided filter is offered only if this ImageMagick release has it.
  #
  @{$OptionTypes[0]}=grep { $_ ne 'guided filter *' } @{$OptionTypes[0]}
    unless HasGuidedFilter();
  #
  # Display Effects form.
  #
  Header(GetTitle(undef));
  print <<XXX;
<div class="card shadow-sm border-0 mb-4">
  <div class="card-body p-4">
    <h1 class="h5 fw-bold mb-2">Apply Effects</h1>
    <p class="text-secondary mb-0">To apply an <a href="$DocumentDirectory/Effects.html" target="help" class="text-decoration-none">effect</a> to your image, select the method and set the parameter value if required (*). Press <strong>Apply Effect</strong> to process.</p>
  </div>
</div>
XXX
  ;
  print $q->start_form(-method=>'POST');
  print $q->hidden(-name=>'CacheID'), "\n";
  print $q->hidden(-name=>'SessionID'), "\n";
  print $q->hidden(-name=>'Path'), "\n";
  print $q->hidden(-name=>'ToolType'), "\n";
  print $q->hidden(-name=>'Name'), "\n";
  print $q->hidden(-name=>'Magick'), "\n";
  print $q->hidden(-name=>'Action',-class=>'btn btn-primary',-value=>'effect'), "\n";
  
  print "<div class=\"card shadow-sm border-0 mb-4\">\n";
  print "<div class=\"card-body p-4\">\n";
  print ChoiceGroup(type=>'radio',name=>'Option',label=>"Choose Effect",
    values=>$OptionTypes[0],default=>'sharpen *',target=>'Parameter',hints=>\%EffectHints);
  print "<div class=\"form-floating mb-3\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Parameter',-name=>'Parameter',-size=>25,-value=>'0.0x1.0',-placeholder=>'Parameter'), "\n";
  print "<label for=\"Parameter\">Parameter</label>\n";
  print "<div class=\"form-text\" id=\"Parameter-hint\" aria-live=\"polite\"></div>\n";
  print "</div>\n";

  print SubmitRow('effect');
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"card shadow-sm border-0 mb-4\">\n";
  print "<div class=\"card-header bg-body-tertiary fw-bold border-0 py-3 px-4\">Effects Properties</div>\n";
  print "<div class=\"card-body p-4\">\n";
  print "<div class=\"row g-3\">\n";
  
  my @methods=OptionList('virtual-pixel');
  print "<div class=\"col-md-6\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'VirtualPixelMethod',-name=>'VirtualPixelMethod',-values=>[@methods]), "\n";
  print "<label for=\"VirtualPixelMethod\">Virtual Pixel Method</label>\n";
  print "</div>\n";
  print "</div>\n";

  my @channels=OptionList('channel');
  print "<div class=\"col-md-6\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'Channel',-name=>'Channel',-values=>[@channels],-default=>'Default'), "\n";
  print "<label for=\"Channel\"><a href=\"$DocumentDirectory/Channel.html\" target=\"help\" class=\"text-decoration-none\">Channel</a></label>\n";
  print "</div>\n";
  print "</div>\n";
  if (HasGuidedFilter())
    {
      print "<div class=\"col-md-6\">\n";
      print "<div class=\"form-floating\">\n";
      print $q->popup_menu(-class=>'form-select',-id=>'GuidedFilterMode',-name=>'GuidedFilterMode',-values=>['auto','channel','gray','color'],-default=>'auto'), "\n";
      print "<label for=\"GuidedFilterMode\">Guided Filter Mode</label>\n";
      print "</div>\n";
      print "</div>\n";
      print "<div class=\"col-md-6 d-flex align-items-center\">\n";
      print "<div class=\"form-check\">\n";
      print $q->checkbox(-class=>'form-check-input',-name=>'Clipboard',-label=>' Use clipboard image as the guide for guided filter.'), "\n";
      print "</div>\n";
      print "</div>\n";
    }

  print "</div>\n";
  print "</div>\n";
  print "</div>\n";
  print SubmitRow('effect','mb-4');
  print $q->end_form, "\n";
  Trailer(1);
}

#
# Enhance image.
#
sub Enhance
{
  my($channel, $image, $parameter, $path, $status);

  #
  # Read image.
  #
  $path=WorkPath(1);
  $image=Image::Magick->new;
  $status=$image->Read("$path/MagickStudio.mpc");
  Error($status,Param('Name')) if $#$image < 0;
  #
  # Enhance image.
  #
  $parameter=Param('Parameter');
  $channel=Param('Channel');
  if (Param('Option') eq 'clipboard as CLUT')
    {
      my($clut, $filename);

      #
      # Use clipboard image as CLUT.
      #
      $filename=$DocumentRoot . $DocumentDirectory . '/clipboard/' .
        Param('SessionID') . '.mpc';
      $clut=Image::Magick->new;
      $status=$clut->Read($filename);
      Error($status,Param('Name')) if $#$clut < 0;
      $status=$image->Clut(image=>$clut,channel=>$channel);
      Error($status,Param('Name')) if "$status";
    }
  $status=$image->Set('virtual-pixel'=>Param('VirtualPixelMethod')) if
    Param('VirtualPixelMethod');
  $status=$image->AutoGamma() if Param('Option') eq 'auto-gamma';
  $status=$image->AutoLevel() if Param('Option') eq 'auto-level';
  $status=$image->BrightnessContrast(levels=>$parameter,channel=>$channel) if
    Param('Option') eq 'brightness-contrast *';
  $status=$image->CLAHE("$parameter") if Param('Option') eq 'clahe *';
  $status=$image->Contrast(sharpen=>'true') if Param('Option') eq 'spiff';
  $status=$image->Contrast(sharpen=>'false') if Param('Option') eq 'dull';
  $status=$image->ContrastStretch(levels=>$parameter,channel=>$channel) if
    Param('Option') eq 'contrast-stretch *';
  $status=$image->Equalize(channel=>$channel) if Param('Option') eq
    'equalize';
  $status=$image->Gamma(gamma=>$parameter,channel=>$channel) if
    Param('Option') eq 'gamma *';
  $status=$image->Level(levels=>$parameter,channel=>$channel) if
    Param('Option') eq 'level *';
  $status=$image->LinearStretch($parameter) if Param('Option') eq
    'linear-stretch *';
  $status=$image->Modulate(hue=>$parameter) if Param('Option') eq 'hue *';
  $status=$image->Modulate(saturation=>$parameter)
    if Param('Option') eq 'saturation *';
  $status=$image->Modulate(brightness=>$parameter)
    if Param('Option') eq 'brightness *';
  $status=$image->Normalize(channel=>$channel) if Param('Option') eq
    'normalize';
  $status=$image->Negate(channel=>$channel) if Param('Option') eq 'negate';
  if (Param('Option') eq 'retinex *')
    {
      my(%arguments, $spread);

      #
      # Multiscale retinex with a color boost.  The parameter is
      # contrast[xbrightness][+max-blur][+number-blurs].
      #
      Error('Retinex requires a newer release of ImageMagick',Param('Name'))
        unless HasRetinex();
      Error('Invalid retinex parameter',
        'expected contrast[xbrightness][+max-blur][+number-blurs], e.g. 1x1+240+3')
        unless $parameter =~
        /^\s*(?:\d+\.?\d*|\.\d+)(?:x(?:\d+\.?\d*|\.\d+)?)?(?:\+\d+(?:\.\d*)?(?:\+\d+)?)?\s*\z/i;
      $spread=lc(Param('RetinexLevelSpread'));
      $image->Set('retinex:level-spread'=>$spread)
        if $spread =~ /^(?:balanced|low|high)\z/;
      %arguments=(geometry=>$parameter);
      $arguments{channel}=$channel if length($channel);
      $status=$image->Retinex(%arguments);
    }
  $status=$image->SigmoidalContrast(geometry=>$parameter,channel=>$channel) if
    Param('Option') eq 'sigmoidal-contrast *';
  Error($status,Param('Name')) if "$status";
  #
  # Write image.
  #
  CreateWorkDirectory(1);
  Header(GetTitle($image));
  $status=$image->Write(filename=>'MagickStudio.mpc');
  Error($status,Param('Name')) if "$status";
  ViewForm($image);
}

#
# Enhance form.
#
sub EnhanceForm
{
  my @OptionTypes=
  [
    'auto-gamma',
    'auto-level',
    'brightness *',
    'brightness-contrast *',
    'clahe *',
    'clipboard as CLUT',
    'contrast-stretch *',
    'dull',
    'equalize',
    'gamma *',
    'hue *',
    'level *',
    'linear-stretch *',
    'negate',
    'normalize',
    'retinex *',
    'saturation *',
    'spiff',
    'sigmoidal-contrast *'
  ];

  #
  # Retinex is offered only if this ImageMagick release has it.
  #
  @{$OptionTypes[0]}=grep { $_ ne 'retinex *' } @{$OptionTypes[0]}
    unless HasRetinex();
  #
  # Display Enhancement form.
  #
  Header(GetTitle(undef));
  print <<XXX;
<div class="card shadow-sm border-0 mb-4">
  <div class="card-body p-4">
    <h1 class="h5 fw-bold mb-2">Enhance Image</h1>
    <p class="text-secondary mb-0">To <a href="$DocumentDirectory/Enhance.html" target="help" class="text-decoration-none">enhance</a> your image, select the method and supply a parameter if required (*). Press <strong>Enhance</strong> to continue.</p>
  </div>
</div>
XXX
  ;
  print $q->start_form(-method=>'POST');
  print $q->hidden(-name=>'CacheID'), "\n";
  print $q->hidden(-name=>'SessionID'), "\n";
  print $q->hidden(-name=>'Path'), "\n";
  print $q->hidden(-name=>'ToolType'), "\n";
  print $q->hidden(-name=>'Name'), "\n";
  print $q->hidden(-name=>'Magick'), "\n";
  print $q->hidden(-name=>'Action',-class=>'btn btn-primary',-value=>'enhance'), "\n";
  
  print "<div class=\"card shadow-sm border-0 mb-4\">\n";
  print "<div class=\"card-body p-4\">\n";
  print ChoiceGroup(type=>'radio',name=>'Option',label=>"Choose Enhancement",
    values=>$OptionTypes[0],default=>'gamma *',target=>'Parameter',hints=>\%EnhanceHints);
  print "<div class=\"form-floating mb-3\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Parameter',-name=>'Parameter',-size=>25,-value=>'1.6',-placeholder=>'Parameter'), "\n";
  print "<label for=\"Parameter\">Parameter</label>\n";
  print "<div class=\"form-text\" id=\"Parameter-hint\" aria-live=\"polite\"></div>\n";
  print "</div>\n";

  print SubmitRow('enhance');
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"card shadow-sm border-0 mb-4\">\n";
  print "<div class=\"card-header bg-body-tertiary fw-bold border-0 py-3 px-4\">Enhance Properties</div>\n";
  print "<div class=\"card-body p-4\">\n";
  print "<div class=\"row g-3\">\n";
  
  my @methods=OptionList('virtual-pixel');
  print "<div class=\"col-md-6\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'VirtualPixelMethod',-name=>'VirtualPixelMethod',-values=>[@methods]), "\n";
  print "<label for=\"VirtualPixelMethod\">Virtual Pixel Method</label>\n";
  print "</div>\n";
  print "</div>\n";

  my @channels=OptionList('channel');
  print "<div class=\"col-md-6\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'Channel',-name=>'Channel',-values=>[@channels],-default=>'Default'), "\n";
  print "<label for=\"Channel\"><a href=\"$DocumentDirectory/Channel.html\" target=\"help\" class=\"text-decoration-none\">Channel</a></label>\n";
  print "</div>\n";
  print "</div>\n";
  if (HasRetinex())
    {
      print "<div class=\"col-md-6\">\n";
      print "<div class=\"form-floating\">\n";
      print $q->popup_menu(-class=>'form-select',-id=>'RetinexLevelSpread',-name=>'RetinexLevelSpread',-values=>['balanced','low','high'],-default=>'balanced'), "\n";
      print "<label for=\"RetinexLevelSpread\">Retinex Level Spread</label>\n";
      print "</div>\n";
      print "</div>\n";
    }

  print "</div>\n";
  print "</div>\n";
  print "</div>\n";
  print SubmitRow('enhance','mb-4');
  print $q->end_form, "\n";
  Trailer(1);
}

#
# Display an error.
#
sub Error
{
  my($message, $qualifier) = @_;

  my($errno);

  $errno=$! ? "$!" : '';
  Header($message) unless $header;
  $message=EscapeHTML($message);
  $qualifier=EscapeHTML($qualifier);
  $qualifier="<p class=\"card-text text-secondary mb-1\">$qualifier</p>"
    if length($qualifier);
  $errno=EscapeHTML($errno);
  $errno="<p class=\"card-text text-muted small mb-0\"><code>$errno</code></p>"
    if length($errno);
  print <<XXX;
<div class="card border-danger shadow-sm mb-4" role="alert">
  <div class="card-body p-4 text-center">
    <div class="text-danger mb-3">
      <svg xmlns="http://www.w3.org/2000/svg" width="48" height="48" fill="currentColor" class="bi bi-exclamation-octagon-fill" viewBox="0 0 16 16" aria-hidden="true">
        <path d="M11.46.146A.5.5 0 0 0 11.107 0H4.893a.5.5 0 0 0-.353.146L.146 4.54A.5.5 0 0 0 0 4.893v6.214a.5.5 0 0 0 .146.353l4.394 4.394a.5.5 0 0 0 .353.146h6.214a.5.5 0 0 0 .353-.146l4.394-4.394a.5.5 0 0 0 .146-.353V4.893a.5.5 0 0 0-.146-.353L11.46.146zM8 4c.535 0 .954.462.9.995l-.35 3.507a.552.552 0 0 1-1.1 0L7.1 4.995A.905.905 0 0 1 8 4zm.002 6a1 1 0 1 1 0 2 1 1 0 0 1 0-2z"/>
      </svg>
    </div>
    <h1 class="h4 card-title text-danger fw-bold mb-2">$message</h1>
    $qualifier
    $errno
    <p class="text-secondary mt-3 mb-3">Go back to correct the problem, or choose a tool from the menu above.</p>
    <button type="button" class="btn btn-outline-secondary px-4" onclick="history.back()">&larr; Go Back</button>
  </div>
</div>
XXX
  ;
  Trailer(0);  # ends the request; does not return
}

#
# Expire files in the workarea that are older than some threshold.
#
sub ExpireFiles
{
  my($path, $age) = @_;

  my(@files, $mtime, $now, $number_files);

  opendir(my $directory,$path) || return;
  @files=grep { !/^\./ && !/^index\.(?:html|php)\z/ } readdir($directory);
  closedir($directory);
  $now=time();
  $number_files=scalar(@files);
  for my $file (@files)
  {
    $mtime=(lstat("$path/$file"))[9];
    next unless defined($mtime);
    next if ($now-$mtime) < $age;
    rmtree("$path/$file",0,1);
    $number_files--;
  }
  ExpireFiles($path,$age/2) if
    ($number_files > $MaxWorkFiles) && ($age > $MinExpireAge);
}

#
# Fetch all the images from an HTTP directory.
#
sub PursueLink
{
  my($prefix, $type, $quote, $url, $base, $depth) = @_;

  $url=url($url,$base)->abs;
  $prefix . $quote . FetchImages($url,$type,$depth) . $quote;
}

sub FetchImages
{
  my($url, $type, $depth) = @_;

  my($base, $content, $content_type, $name, $plain_url, $result, $seen,
    $suffix);

  $url=url($url) unless ref($url);
  if ($depth == 0)
    {
      #
      # Limit to URLs below this one.
      #
      $fetch_count=0;
      $prefix=url($url);
      eval
      {
        $prefix->eparams(undef);
        $prefix->equery(undef);
      };
      $_=$prefix->epath;
      s|[^/]+$||;
      $prefix->epath($_);
      $prefix=$prefix->as_string;
      %seen=();
      $length=0;
      FetchImages($url,$type,$depth+1);
      return(undef);
    }
  $type||='a';
  $type='img' if $type eq 'body';
  $depth||=0;
  return($url->as_string) if $url->scheme eq 'mailto';
  $plain_url=$url->clone;
  $plain_url->frag(undef);
  $seen=$seen{$plain_url->as_string};
  if ($seen)
    {
      my($fragment);

      #
      # We have already seen this document.
      #
      $fragment=$url->frag;
      $seen.="#$fragment" if defined($fragment);
      return($seen);
    }
  return($url) if $depth > 2;  # no recursion
  return $url->as_string if ($type ne 'img') and
    ($url->as_string !~ /^\Q$prefix/);
  #
  # Fetch image.
  #
  Error('Too many documents in the HTTP directory',$plain_url->as_string)
    if ++$fetch_count > $MaxFetchImages;
  $result=FetchAgent()->get($url);
  if (!$result->is_success)
    {
      $seen{$plain_url->as_string}="*BAD*";
      return("*BAD*");
    }
  $content=$result->content;
  $content_type=$result->content_type;
  #
  # Construct an image name.
  #
  $url=$result->request->url;
  $url=url($url) unless ref($url);
  $name=$url->path;
  $name=~s|.*/||;
  $name=~s|\..*||;
  $name="index" unless length($name);
  $name=SafeBasename($name);
  $suffix=media_suffix($content_type);
  $name.=".$suffix" if defined($suffix) && ($suffix =~ /^[A-Za-z0-9]{1,8}\z/);
  $seen{$plain_url->as_string}=$name;
  if ($content_type ne "text/html")
    {
      #
      # Save image to disk.
      #
      return($name) unless $content_type =~ m{^image/}i;
      return($name) if $name =~ /^(?:back|blank|image2)\.gif\z/;
      $length+=length($content);
      Error('Image size exceeds maximum allowable',$plain_url->as_string)
        if $result->header('Client-Aborted') ||
           ($length >= (1024*$MaxFilesize));
      open(my $file,'>',$name) || Error('Unable to write image file',$name);
      binmode($file);
      print $file $content;
      close($file);
      return($name);
    }
  #
  # Follow the links in this HTML document.
  #
  $base=$result->base;
  $content=~s/(<\s*(img|a|body)\b[^>]+\b(?:src|href|background)\s*=\s*)(["']?)([^>\s]+)\3/PursueLink($1,lc($2),$3,$4,$base,$depth+1)/gie;       #";
  return($name);
}

#
# File transfer the image to a remote FTP server.
#
sub FileTransfer
{
  my($basename, $directory, $filename, $format, $hostname, $image, $password,
     $path, $reason, $request, $response, $status, $url, $user_agent,
     $username);

  #
  # Read image.
  #
  $path=WorkPath(1);
  $image=Image::Magick->new;
  $status=$image->Read("$path/MagickStudio.mpc");
  Error($status,Param('Name')) if $#$image < 0;
  $basename=Param('Name');
  $format=CheckWriteFormat(Param('Magick'));
  #
  # Construct FTP URL.
  #
  $action='output';
  $hostname=GetHostname($q->remote_host());
  $hostname=Param('Hostname') if Param('Hostname');
  Error('Unable to upload image','the FTP server name is not valid') unless
    $hostname =~ /^[A-Za-z0-9](?:[A-Za-z0-9.-]{0,253}[A-Za-z0-9])?\z/;
  $reason=CheckHost($hostname);
  Error('Unable to upload image',$reason) if defined($reason);
  $username='anonymous';
  $username=Param('Username') if Param('Username');
  $password="$username\@$hostname";
  $password=Param('Password') if Param('Password');
  $directory=uri_escape(Param('Directory'),"^A-Za-z0-9") if Param('Directory');
  $filename="$basename.$format";
  $filename=uri_escape(Param('Filename'),"^A-Za-z0-9") if Param('Filename');
  $url="ftp://$hostname/$filename";
  $url="ftp://$hostname/$directory/$filename" if Param('Directory');
  $q->delete('Password');
  $q->delete('Filename');
  SaveQueryState(Param('SessionID'),'FileTransfer');
  #
  # Upload image.
  #
  $user_agent=LWP::UserAgent->new(timeout=>$Timeout,
    protocols_allowed=>['ftp']);
  $user_agent->agent('MagickStudio/1.0 ' . $user_agent->agent);
  $user_agent->env_proxy if $ENV{'ftp_proxy'};
  $request=HTTP::Request->new(PUT=>$url);
  $request->header('Content-Type','C');
  $request->authorization_basic($username,$password);
  $request->proxy_authorization_basic($username,$password);
  if (open(my $fh,'<:raw',"$path/$basename.$format"))
    {
      local $/;

      #
      # Send the file the visitor converted, with its quality, depth, etc.
      #
      $request->content(scalar(<$fh>));
      close($fh);
    }
  else
    {
      $image->Set(magick=>$format);
      $request->content($image->ImageToBlob());
    }
  $response=$user_agent->request($request);
  Error('Unable to upload image',$response->status_line) unless
    $response->is_success;
  Warning('Image uploaded',uri_unescape($url));
}

#
# Special Effects form.
#
sub FXForm
{
  my @OptionTypes =
  [
    'channel F(x) *',
    'charcoal drawing *',
    'clut',
    'color-matrix *',
    'connected components *',
    'convolve *',
    'distort *',
    'evaluate *',
    'forward Fourier transform',
    'function *',
    'F(x) *',
    'hald-clut',
    'implode *',
    'integral',
    'inverse Fourier transform',
    'morph *',
    'morphology *',
    'mosaic',
    'oil paint *',
    'sepia tone *',
    'shadow *',
    'sketch *',
    'solarize *',
    'stegano *',
    'stereo',
    'swirl *',
    'tint',
    'vignette *',
    'wave *',
    'wavelet denoise *'
  ];

  #
  # Display Effects form.
  #
  Header(GetTitle(undef));
  print <<XXX;
<div class="card shadow-sm border-0 mb-4">
  <div class="card-body p-4">
    <h1 class="h5 fw-bold mb-2">Special Effects (F/X)</h1>
    <p class="text-secondary mb-0">To apply special <a href="$DocumentDirectory/FX.html" target="help" class="text-decoration-none">effects</a>, choose an option and supply parameter values if required (*). Press <strong>Apply Effect</strong> to execute.</p>
  </div>
</div>
XXX
  ;
  print $q->start_form(-method=>'POST');
  print $q->hidden(-name=>'CacheID'), "\n";
  print $q->hidden(-name=>'SessionID'), "\n";
  print $q->hidden(-name=>'Path'), "\n";
  print $q->hidden(-name=>'ToolType'), "\n";
  print $q->hidden(-name=>'Name'), "\n";
  print $q->hidden(-name=>'Magick'), "\n";
  print $q->hidden(-name=>'Action',-class=>'btn btn-primary',-value=>'effect'), "\n";
  
  print "<div class=\"card shadow-sm border-0 mb-4\">\n";
  print "<div class=\"card-body p-4\">\n";
  print ChoiceGroup(type=>'radio',name=>'Option',label=>"Choose Special Effect",
    values=>$OptionTypes[0],default=>'swirl *',target=>'Parameter',hints=>\%FXHints);
  print "<div class=\"form-floating mb-3\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Parameter',-name=>'Parameter',-size=>25,-value=>'60',-placeholder=>'Parameter'), "\n";
  print "<label for=\"Parameter\">Parameter</label>\n";
  print "<div class=\"form-text\" id=\"Parameter-hint\" aria-live=\"polite\"></div>\n";
  print "</div>\n";

  print SubmitRow('effect');
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"card shadow-sm border-0 mb-4\">\n";
  print "<div class=\"card-header bg-body-tertiary fw-bold border-0 py-3 px-4\">F/X Properties</div>\n";
  print "<div class=\"card-body p-4\">\n";
  
  my @distorts=OptionList('distort');
  my @operators=OptionList('evaluate');
  my @functions=OptionList('function');

  print "<div class=\"row g-3 mb-3\">\n";
  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'DistortType',-name=>'DistortType',-values=>[@distorts],-default=>'Arc'), "\n";
  print "<label for=\"DistortType\">Distort Type</label>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'EvaluateType',-name=>'EvaluateType',-values=>[@operators],-default=>'Sin'), "\n";
  print "<label for=\"EvaluateType\">Evaluate Type</label>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'FunctionType',-name=>'FunctionType',-values=>[@functions],-default=>'Sinusoid'), "\n";
  print "<label for=\"FunctionType\">Function Type</label>\n";
  print "</div>\n";
  print "</div>\n";
  print "</div>\n";

  my @morph_methods=OptionList('morphology');
  my @virt_methods=OptionList('virtual-pixel');
  my @channels=OptionList('channel');

  print "<div class=\"row g-3 mb-3\">\n";
  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'MorphologyMethod',-name=>'MorphologyMethod',-values=>[@morph_methods],-default=>'Dilate'), "\n";
  print "<label for=\"MorphologyMethod\">Morphology Method</label>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'VirtualPixelMethod',-name=>'VirtualPixelMethod',-values=>[@virt_methods]), "\n";
  print "<label for=\"VirtualPixelMethod\">Virtual Pixel Method</label>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'Channel',-name=>'Channel',-values=>[@channels],-default=>'Default'), "\n";
  print "<label for=\"Channel\"><a href=\"$DocumentDirectory/Channel.html\" target=\"help\" class=\"text-decoration-none\">Channel</a></label>\n";
  print "</div>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"row g-3 mb-3\">\n";
  print "<div class=\"col-md-6\">\n";
  print ColorField('BackgroundColor','black','Background Color');
  print "</div>\n";

  print "<div class=\"col-md-6\">\n";
  print ColorField('FillColor','white','Fill Color');
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"mt-3\">\n";
  print "<h6 class=\"fw-bold mb-3\">Miscellaneous options</h6>\n";
  print "<div class=\"form-check mb-2\">\n";
  print $q->checkbox(-class=>'form-check-input',-name=>'Repage',-checked=>'true',-label=>' Reset page geometry.'), "\n";
  print "</div>\n";
  print "<div class=\"form-check\">\n";
  print $q->checkbox(-class=>'form-check-input',-name=>'Clipboard',-label=>' Use clipboard image as source for F(x).'), "\n";
  print "</div>\n";
  print "</div>\n";

  print "</div>\n";
  print "</div>\n";
  print SubmitRow('effect','mb-4');
  print $q->end_form, "\n";
  Trailer(1);
}

#
# Return hostname from host address.
#
sub GetAddress
{
  my($hostname) = @_;

  my $address = inet_ntoa(
    scalar gethostbyname( $hostname || 'localhost' )
  );
  $address;
}

#
# Return hostname from host address.
#
my(%HostnameCache);

sub GetHostname
{
  my($address) = @_;

  my($hostname, $name, $packed);

  return('localhost') unless defined($address) && length($address);
  return($HostnameCache{$address}) if exists($HostnameCache{$address});
  %HostnameCache=() if scalar(keys(%HostnameCache)) > 1024;
  $hostname=$address;
  if ($address =~ /^\d+\.\d+\.\d+\.\d+\z/)
    {
      $packed=inet_aton($address);
      $name=gethostbyaddr($packed,AF_INET) if defined($packed);
      $hostname=$name if defined($name) && ($name =~ /^[A-Za-z0-9.-]+\z/);
    }
  $HostnameCache{$address}=$hostname;
  return($hostname);
}

#
# Return the average number of jobs in the run queue over the last minute.
# The value is cached for a couple of seconds because the one-minute load
# average moves slowly and several code paths ask for it during one request.
#
my($CachedLoadAverage, $CachedLoadTime)=(0,0);

sub GetLoadAverage
{
  my($load_average, $now, $os);

  $now=time();
  return($CachedLoadAverage) if ($now-$CachedLoadTime) < 2;
  unless ($os = $^O)
  {
    require Config;
    $os=$Config::Config{'osname'};
  }
  $load_average=0;
  return($load_average) if $os =~ /Win/i;
  if (open(my $fh,'<','/proc/loadavg'))
    {
      my $line=<$fh>;
      close($fh);
      $load_average=$1 if defined($line) && ($line =~ /^\s*([\d.]+)/);
    }
  else
    {
      my $uptime=`uptime`;
      $load_average=$1 if defined($uptime) &&
        ($uptime =~ /average[s]?:\s+([\d.]+)/);
    }
  $CachedLoadAverage=$load_average+0.0;
  $CachedLoadTime=$now;
  $CachedLoadAverage;
}

#
# Bail out immediately (no sleeping, no further work) when the server load
# exceeds the threshold.  The client gets a 503 with a Retry-After header (so
# browsers, crawlers, and monitors know the condition is temporary) and the
# FastCGI worker is freed for the next request.
#
sub ExitIfBusy
{
  return unless GetLoadAverage() > $LoadAverageThreshold;
  $!=0;
  Header('Server is too busy',-status=>'503 Service Unavailable',
    -Retry_After=>60,-Cache_Control=>'no-store') unless $header;
  Error('Server is too busy','try again later');
  die "FCGI_DONE\n";
}

#
# Generate the standard HTML title.
#
sub GetTitle
{
  my($image) = @_;

  my($height, $title, $width);

  if ($image)
    { ($width,$height)=$image->Get('columns','rows'); }
  else
    {
      my($format, $path, $size);

      $path=WorkPath();
      $image=Image::Magick->new;
      ($width,$height,$size,$format)=$image->Ping("$path/MagickStudio.mpc");
    }
  $title=Param('Name') . '.' . Param('Magick') .  '  ' .  $width .
    'x' . $height;
  $title;
}

#
# Print the standard HTML header with the MagickStudio logo.
#
sub Header
{
  my($title, @attributes) = @_;

  my($author, $cacheID, $download_off, $has_image, $magick, $name, $p,
     $page_title, $path, $script, $sessionID, %tools, $tools_off, $tooltype,
     $url);

  #
  # Initialize tool types.
  #
  $tools{'Annotate'}='';
  $tools{'Colormap'}='';
  $tools{'Compare'}='';
  $tools{'Composite'}='';
  $tools{'Decorate'}='';
  $tools{'Download'}='';
  $tools{'Draw'}='';
  $tools{'Effects'}='';
  $tools{'Enhance'}='';
  $tools{'FX'}='';
  $tools{'Identify'}='';
  $tools{'Resize'}='';
  $tools{'Transform'}='';
  $tools{'Upload'}='';
  $tools{'View'}='';
  $q->param(-name=>'ToolType',-value=>'View') unless
    defined(Param('ToolType'));
  $tooltype=Param('ToolType');
  $tools{$tooltype}.='active';
  #
  # Print the standard HTML header with the MagickStudio logo.
  #
  $header=1;
  print $q->header(-charset=>'UTF-8',-expires=>$ExpireCache,
    -Referrer_Policy=>'same-origin',-X_Content_Type_Options=>'nosniff',
    @attributes), "\n";
  $page_title=EscapeHTML($title);
  $author=EscapeHTML(uri_escape($ContactInfo));
  $has_image=IsWorkPath(Param('Path'));
  $tools_off=$has_image ? '' : 'disabled';
  $download_off=$has_image ? '' : 'disabled="disabled"';
  print <<XXX;
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover" />
<meta name="color-scheme" content="light dark" />
<title>$page_title</title>
<link rev="made" href="mailto:$author" />
<link rel="icon" href="$DocumentDirectory/images/wand.png"/>
<link rel="shortcut icon" href="$DocumentDirectory/images/wand.ico" type="image/x-icon"/>
<script>
  function setTheme(theme) {
    try { localStorage.setItem('theme', theme); } catch (e) {}
    updateThemeIcon(theme);
    document.documentElement.setAttribute('data-bs-theme', theme === 'auto' ? getSystemTheme() : theme);
  }
  function getSystemTheme() {
    return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  }
  function updateThemeIcon(theme) {
    const iconMap = {
      light: '☀️',
      dark: '🌙',
      auto: '🌓'
    };
    const el = document.getElementById('currentThemeIcon');
    if (el) el.textContent = iconMap[theme] || '🌓';
  }
  (function() {
    // Runs before the first paint, so the page never flashes the wrong theme.
    let savedTheme = 'auto';
    try { savedTheme = localStorage.getItem('theme') || 'auto'; } catch (e) {}
    document.documentElement.setAttribute('data-bs-theme', savedTheme === 'auto' ? getSystemTheme() : savedTheme);
    document.addEventListener('DOMContentLoaded', () => updateThemeIcon(savedTheme));
  })();
</script>
<link rel="preconnect" href="https://cdn.jsdelivr.net" crossorigin="anonymous" />
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/bootstrap\@5.3.8/dist/css/bootstrap.min.css" crossorigin="anonymous" />
<script async src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client=ca-pub-3129977114552745" crossorigin="anonymous"></script>
<style>
  html { scroll-behavior: smooth; }
  \@media (prefers-reduced-motion: reduce) {
    html { scroll-behavior: auto; }
    * { transition: none !important; }
  }
  body { padding-top: 4.5rem; }
  .card { border: 1px solid var(--bs-border-color-translucent) !important; }
  main { min-width: 0; }
  main .card-body > p { max-width: 72ch; }
  main .card-body.text-center > p { margin-left: auto; margin-right: auto; }
  main table td { padding: 0.35rem 0.75rem 0.35rem 0; vertical-align: middle; }
  main table td label { display: inline-flex; align-items: center; gap: 0.45rem; cursor: pointer; }
  .sidebar-sticky { position: sticky; top: 5.5rem; }

  /* Help links: dotted underline; clickable inside a floating label once it has floated. */
  .form-floating > label a, a.ms-help {
    text-decoration: underline dotted !important;
    text-underline-offset: 0.2em;
    cursor: help;
  }
  .form-floating > .form-control:focus ~ label a,
  .form-floating > .form-control:not(:placeholder-shown) ~ label a,
  .form-floating > .form-select ~ label a { pointer-events: auto; }

  /* Option grids (radio buttons and checkboxes shown as toggle buttons). */
  .ms-choices {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(8.75rem, 1fr));
    gap: 0.5rem;
  }
  \@media (min-width: 576px) {
    .ms-choices { grid-template-columns: repeat(auto-fill, minmax(10.5rem, 1fr)); }
  }
  .ms-choices .btn {
    --bs-btn-color: var(--bs-body-color);
    --bs-btn-border-color: var(--bs-border-color);
    --bs-btn-hover-color: var(--bs-body-color);
    --bs-btn-hover-bg: var(--bs-tertiary-bg);
    --bs-btn-hover-border-color: var(--bs-secondary-color);
    --bs-btn-active-color: #fff;
    --bs-btn-active-bg: var(--bs-primary);
    --bs-btn-active-border-color: var(--bs-primary);
    --bs-btn-padding-y: 0.45rem;
    --bs-btn-font-size: 0.9375rem;
    text-align: left;
  }
  .ms-star { margin-left: 0.2em; opacity: 0.6; }
  .ms-unused { opacity: 0.55; }
  .ms-example { text-decoration: none; }

  /* Color picker beside a color field. */
  .input-group > .ms-color { flex: 0 0 3.25rem; width: 3.25rem; height: auto; padding: 0.5rem; }
  .ms-color::-webkit-color-swatch-wrapper { padding: 0; }
  .ms-color::-webkit-color-swatch { border: 1px solid var(--bs-border-color); border-radius: 0.25rem; }
  .ms-color::-moz-color-swatch { border: 1px solid var(--bs-border-color); border-radius: 0.25rem; }
  /* A value the picker cannot show (none, a pattern, ...) is struck through. */
  .ms-color-unset::-webkit-color-swatch {
    background: linear-gradient(to top right, transparent 46%, var(--bs-danger) 46% 54%, transparent 54%) var(--bs-body-bg) !important;
  }
  .ms-color-unset::-moz-color-swatch {
    background: linear-gradient(to top right, transparent 46%, var(--bs-danger) 46% 54%, transparent 54%) var(--bs-body-bg) !important;
  }
  .ms-swatch {
    display: inline-block;
    width: 1em;
    height: 1em;
    border: 1px solid var(--bs-border-color);
    border-radius: 0.2em;
    vertical-align: -0.125em;
  }

  /* Image canvas: a checkerboard shows through transparent pixels. */
  .ms-canvas {
    display: inline-block;
    max-width: 100%;
    overflow: hidden;
    line-height: 0;
    border: 1px solid var(--bs-border-color);
    border-radius: var(--bs-border-radius);
    background: repeating-conic-gradient(var(--bs-secondary-bg) 0% 25%, var(--bs-body-bg) 0% 50%) 50% / 20px 20px;
  }
  .ms-canvas input[type="image"], .ms-canvas img { display: block; max-width: 100%; height: auto; }
  .ms-canvas input[type="image"] { cursor: crosshair; }
  form.ms-busy .ms-canvas { opacity: 0.6; }
  form.ms-busy .ms-canvas input[type="image"] { cursor: progress; }

  /* Upload drop zone. */
  .ms-dropzone {
    padding: 1.5rem;
    text-align: center;
    border: 2px dashed var(--bs-border-color);
    border-radius: var(--bs-border-radius-lg);
    transition: border-color 0.15s ease, background-color 0.15s ease;
  }
  .ms-dropzone.ms-dragover { border-color: var(--bs-primary); background-color: var(--bs-primary-bg-subtle); }
  .ms-dropzone.ms-too-large { border-color: var(--bs-danger); }
  .ms-dropzone.ms-too-large [data-dropzone-status] { color: var(--bs-danger-text-emphasis); }
  .ms-or {
    display: flex;
    align-items: center;
    gap: 0.75rem;
    margin-bottom: 1rem;
    color: var(--bs-secondary-color);
    font-size: 0.875rem;
  }
  .ms-or::before, .ms-or::after { content: ""; flex: 1; border-top: 1px solid var(--bs-border-color); }

  /* Collapsible cards. */
  details.ms-advanced > summary { cursor: pointer; list-style: none; }
  details.ms-advanced > summary::-webkit-details-marker { display: none; }
  details.ms-advanced > summary::before {
    content: "";
    display: inline-block;
    width: 0.5em;
    height: 0.5em;
    margin-right: 0.75rem;
    border-right: 2px solid currentColor;
    border-bottom: 2px solid currentColor;
    transform: translateY(-0.15em) rotate(-45deg);
    transition: transform 0.15s ease;
  }
  details.ms-advanced[open] > summary::before { transform: translateY(-0.25em) rotate(45deg); }
  details.ms-advanced:not([open]) > summary { border-radius: inherit; }

  .ms-dot { display: inline-block; width: 0.6rem; height: 0.6rem; border-radius: 50%; }
  .ms-figure { margin: 0; min-width: 0; text-align: center; }
  .ms-figure img { max-width: 100%; height: auto; }

  #backToTopBtn {
    position: fixed;
    bottom: 1.5rem;
    right: 1.5rem;
    z-index: 1050;
    width: 2.85rem;
    height: 2.85rem;
    opacity: 0;
    visibility: hidden;
    transform: translateY(10px);
    transition: opacity 0.25s ease, transform 0.25s ease, visibility 0.25s ease;
  }
  #backToTopBtn.show {
    opacity: 1;
    visibility: visible;
    transform: translateY(0);
  }
</style>
<link rel="stylesheet" type="text/css" href="$DocumentDirectory/assets/magick-css.php" />
</head>
<body id="top" class="bg-body text-body d-flex flex-column min-vh-100">
<a class="visually-hidden-focusable position-absolute top-0 start-0 m-2 p-2 bg-body rounded shadow" style="z-index: 1100;" href="#main">Skip to content</a>
XXX
  ;
  #
  # Everything interpolated into the page below is escaped here.
  #
  $script=EscapeHTML($q->script_name);
  $cacheID=EscapeHTML(Param('CacheID'));
  $sessionID=EscapeHTML(Param('SessionID'));
  $path=EscapeHTML(Param('Path'));
  $name=EscapeHTML(Param('Name'));
  $magick=EscapeHTML(Param('Magick'));
  $url='';
  for $p ('CacheID','SessionID','Path','Name','Magick')
  {
    $url.="$p=" . uri_escape(Param($p)) . ';' if length(Param($p));
  }
  $url=EscapeHTML($q->script_name . '?' . $url . 'Action=mogrify');
  $NavURL=$url;
  print <<XXX;
  <nav class="navbar navbar-expand-md navbar-dark bg-dark fixed-top shadow-sm border-bottom border-secondary border-opacity-25">
  <div class="container-xl">
    <a class="navbar-brand fw-bold d-flex align-items-center gap-2" href="$DocumentDirectory/">
      <img id="icon" alt="ImageMagick Online Studio" width="32" height="32" src="$DocumentDirectory/images/wand.png"/>
      <span>Magick Studio</span>
    </a>
    <button class="navbar-toggler" type="button" data-bs-toggle="collapse" data-bs-target="#magick-navbars" aria-controls="magick-navbars" aria-expanded="false" aria-label="Toggle navigation">
      <span class="navbar-toggler-icon"></span>
    </button>

    <div class="collapse navbar-collapse" id="magick-navbars">
      <ul class="navbar-nav me-auto mb-2 mb-md-0">
        <li class="nav-item ms-md-2 dropdown">
          <a class="nav-link dropdown-toggle $tools_off $tools{'View'} $tools{'Identify'}" href="#" id="view" data-bs-toggle="dropdown" aria-expanded="false">View</a>
          <ul class="dropdown-menu shadow border-0" aria-labelledby="view">
            <li><a class="dropdown-item $tools{'View'}" href="$url;ToolType=View">View</a></li>
            <li><a class="dropdown-item $tools{'Identify'}" href="$url;ToolType=Identify">Identify</a></li>
          </ul>
        </li>
        <li class="nav-item dropdown">
          <a class="nav-link dropdown-toggle $tools_off $tools{'Transform'} $tools{'Resize'}" href="#" id="transform" data-bs-toggle="dropdown" aria-expanded="false">Transform</a>
          <ul class="dropdown-menu shadow border-0" aria-labelledby="transform">
            <li><a class="dropdown-item $tools{'Transform'}" href="$url;ToolType=Transform">Transform</a></li>
            <li><a class="dropdown-item $tools{'Resize'}" href="$url;ToolType=Resize">Resize</a></li>
          </ul>
        </li>
        <li class="nav-item dropdown">
          <a class="nav-link dropdown-toggle $tools_off $tools{'Effects'} $tools{'FX'} $tools{'Enhance'} $tools{'Colormap'}" href="#" id="effects" data-bs-toggle="dropdown" aria-expanded="false">Effects</a>
          <ul class="dropdown-menu shadow border-0" aria-labelledby="effects">
            <li><a class="dropdown-item $tools{'Effects'}" href="$url;ToolType=Effects">Effects</a></li>
            <li><a class="dropdown-item $tools{'FX'}" href="$url;ToolType=FX">F/X</a></li>
            <li><a class="dropdown-item $tools{'Enhance'}" href="$url;ToolType=Enhance">Enhance</a></li>
            <li><a class="dropdown-item $tools{'Colormap'}" href="$url;ToolType=Colormap">Colormap</a></li>
          </ul>
        </li>
        <li class="nav-item dropdown">
          <a class="nav-link dropdown-toggle $tools_off $tools{'Decorate'} $tools{'Annotate'} $tools{'Draw'}" href="#" id="decorate" data-bs-toggle="dropdown" aria-expanded="false">Decorate</a>
          <ul class="dropdown-menu shadow border-0" aria-labelledby="decorate">
            <li><a class="dropdown-item $tools{'Decorate'}" href="$url;ToolType=Decorate">Decorate</a></li>
            <li><a class="dropdown-item $tools{'Annotate'}" href="$url;ToolType=Annotate">Annotate</a></li>
            <li><a class="dropdown-item $tools{'Draw'}" href="$url;ToolType=Draw">Draw</a></li>
          </ul>
        </li>
        <li class="nav-item dropdown">
          <a class="nav-link dropdown-toggle $tools_off $tools{'Composite'} $tools{'Compare'}" href="#" id="composite" data-bs-toggle="dropdown" aria-expanded="false">Composite</a>
          <ul class="dropdown-menu shadow border-0" aria-labelledby="composite">
            <li><a class="dropdown-item $tools{'Composite'}" href="$url;ToolType=Composite">Composite</a></li>
            <li><a class="dropdown-item $tools{'Compare'}" href="$url;ToolType=Compare">Compare</a></li>
          </ul>
        </li>
      </ul>
      <div class="d-flex align-items-center gap-2">
        <form class="d-flex m-0" action="$script">
          <input type="hidden" name="CacheID" value="$cacheID" />
          <input type="hidden" name="SessionID" value="$sessionID" />
          <input type="hidden" name="Path" value="$path" />
          <input type="hidden" name="Name" value="$name" />
          <input type="hidden" name="Magick" value="$magick" />
          <input type="hidden" name="ToolType" value="Upload" />
          <button class="btn btn-outline-light btn-sm fw-semibold px-3 text-nowrap" type="submit">New Image</button>
        </form>
        <form class="d-flex m-0" action="$script">
          <input type="hidden" name="Action" value="mogrify" />
          <input type="hidden" name="CacheID" value="$cacheID" />
          <input type="hidden" name="SessionID" value="$sessionID" />
          <input type="hidden" name="Path" value="$path" />
          <input type="hidden" name="Name" value="$name" />
          <input type="hidden" name="Magick" value="$magick" />
          <input type="hidden" name="ToolType" value="Download" />
          <button class="btn btn-success btn-sm fw-semibold px-3" type="submit" $download_off>Download</button>
        </form>
        <div class="dropdown">
          <button class="btn btn-link nav-link dropdown-toggle px-2 text-light" type="button" id="themeDropdown" data-bs-toggle="dropdown" aria-expanded="false" aria-label="Color theme">
            <span id="currentThemeIcon">🌓</span>
          </button>
          <ul class="dropdown-menu dropdown-menu-end shadow border-0" aria-labelledby="themeDropdown">
            <li><button type="button" class="dropdown-item" onclick="setTheme('light')">☀️ Light</button></li>
            <li><button type="button" class="dropdown-item" onclick="setTheme('dark')">🌙 Dark</button></li>
            <li><button type="button" class="dropdown-item" onclick="setTheme('auto')">🌓 Auto</button></li>
          </ul>
        </div>
      </div>
    </div>
  </div>
  </nav>

<div class="container-xl px-3 px-md-4 pt-3 flex-grow-1">
  <div class="row g-4">
    <!-- Main Content Column -->
    <main id="main" role="main" class="col-lg-9">
XXX
  ;
}

#
# Identify an image.
#
sub Identify
{
  my($class, $filename, $format, $height, $image, $images, $matte,
    $magick, $path, $status, $width, $x);

  #
  # Read image.
  #
  $path=WorkPath(1);
  $images=Image::Magick->new(precision=>6);
  $status=$images->Read("$path/MagickStudio.mpc");
  Error($status,Param('Name')) if $#$images < 0;
  $magick=Param('Magick');
  $filename=Param('Name') . '.' . $magick;
  $images->Set(filename=>$filename,magick=>$magick);
  #
  # Display image on web page.
  #
  Header(GetTitle($images));
  print <<XXX;
<div class="card shadow-sm border-0 mb-4">
  <div class="card-body p-4">
    <h1 class="h5 fw-bold mb-3">Image Information: <code>$filename</code></h1>
    <div class="bg-body-tertiary rounded border p-3">
      <pre class="mb-0 overflow-auto text-body-secondary" style="max-height: 65vh;"><code>
XXX
  ;
  my $info="$path/MagickStudio.txt";
  open(my $fh,'>',$info) || Error('Unable to identify image',$info);
  $images->Identify(file=>$fh);
  close($fh);
  if (open($fh,'<',$info))
    {
      local $/;
      my $text=<$fh>;
      close($fh);
      print $q->escapeHTML($text);
    }
  unlink($info);
  print <<XXX;
</code></pre>
    </div>
  </div>
</div>
XXX
  ;
  Trailer(1);
}

#
# Choose the appropriate Web page based on the ToolType parameter.
#
sub Mogrify
{
  my ($function, $tooltype, %Tools);

  %Tools=
  (
    'Upload'=>\&UploadForm,
    'View'=>\&ViewForm,
    'Identify'=>\&Identify,
    'Download'=>\&DownloadForm,
    'Colormap'=>\&ColormapForm,
    'Resize'=>\&ResizeForm,
    'Transform'=>\&TransformForm,
    'Enhance'=>\&EnhanceForm,
    'Effects'=>\&EffectsForm,
    'FX'=>\&FXForm,
    'Decorate'=>\&DecorateForm,
    'Annotate'=>\&AnnotateForm,
    'Draw'=>\&DrawForm,
    'Composite'=>\&CompositeForm,
    'Compare'=>\&CompareForm,
    'Comment'=>\&CommentForm
  );

  $tooltype=Param('ToolType');
  View() unless defined($tooltype);
  Error('Unable to view image','no path is defined') unless Param('Path');
  RestoreQueryState(Param('SessionID'),Param('Path'),
    $tooltype);
  $function=$Tools{$tooltype};
  &$function() if defined($function);
  Error('Request failed due to malformed query');
}

#
# Per-IP sliding-window rate limiter shared across all FastCGI workers.
#
# State lives in a Cache::FastMmap memory-mapped file, so every worker sees
# the same counters and they survive worker recycling.  Each entry holds the
# hit timestamps (packed 32-bit ints) from the last $RateLimitWindow seconds.
# Entries expire on their own once an IP goes idle, so no sweeper is needed.
#
my($RateCache, $RateCachePid);

sub RateCache
{
  if (!$RateCache || ($RateCachePid != $$))
    {
      my($lock);

      #
      # Serialize creation: workers racing to create the share file at the
      # same moment (e.g. after a reboot) would otherwise clobber each other.
      #
      open($lock,'>>',$RateLimitLockFile) || return(undef);
      flock($lock,LOCK_EX) || do { close($lock); return(undef); };
      $RateCache=Cache::FastMmap->new(
        share_file=>$RateLimitShareFile,
        init_file=>0,          # never wipe entries written by other workers
        unlink_on_exit=>0,
        cache_size=>$RateLimitCacheSize,
        page_size=>$RateLimitPageSize,
        expire_time=>$RateLimitWindow+5,
        raw_values=>1          # values are packed by us, no serializer
      );
      flock($lock,LOCK_UN);
      close($lock);
      $RateCachePid=$$;
    }
  return($RateCache);
}

sub RateLimitKey
{
  my($ip);

  $ip=$q->remote_addr() || 'unknown';
  if ($ip =~ /:/)
    {
      my($binary);

      #
      # IPv6: rate limit per prefix (/64 by default), since a client
      # typically controls a whole prefix.
      #
      my($bytes);

      $binary=inet_pton(AF_INET6,$ip);
      return('unknown') unless defined($binary);
      $bytes=int(($RateLimitIPv6Prefix || 64)/8);
      $bytes=16 if $bytes > 16;
      $bytes=1 if $bytes < 1;
      return('v6:' . unpack('H*',substr($binary,0,$bytes)));
    }
  $ip=~s/[^0-9.]//g;
  $ip='unknown' if $ip eq '';
  return($ip);
}

sub RateLimitExceeded
{
  my($blocked, $cache, $now);

  $cache=eval { RateCache() };
  return(0) unless $cache;  # fail open if the cache is unavailable
  $now=time();
  $blocked=0;
  eval
  {
    $cache->get_and_set(RateLimitKey(),sub
    {
      my(undef, $packed) = @_;

      my @hits=grep { (($now-$_) >= 0) && (($now-$_) < $RateLimitWindow) }
        unpack('N*',defined($packed) ? $packed : '');
      if (scalar(@hits) >= $RateLimitMaxHits)
        { $blocked=1; }
      else
        { push(@hits,$now); }
      return(pack('N*',@hits));
    });
  };
  return($blocked);
}

#
# Resize image.
#
sub Resize
{
  my($blur, $filter, $geometry, $image, $montage, $path, $status, $support,
    $value);

  #
  # Read image.
  #
  $path=WorkPath(1);
  $image=Image::Magick->new;
  $status=$image->Read("$path/MagickStudio.mpc");
  Error($status,Param('Name')) if $#$image < 0;
  #
  # Resize image.
  #
  $image->Set(gravity=>Param('Gravity'));
  $geometry='100%';
  $geometry=Param('Geometry') if Param('Geometry');
  if (Param('Algorithm') eq 'resample *')
    { CheckResampleArea($geometry,$image); }
  elsif (Param('Algorithm') eq 'double size')
    { CheckImageArea('200%',$image); }
  elsif (Param('Algorithm') ne 'half size')
    { CheckImageArea($geometry,$image); }
  $filter='Undefined';
  $filter=Param('FilterType') if Param('FilterType');
  $image->Set('filter:support'=>Param('SupportFactor'))
    if Param('SupportFactor');
  $image->Set('filter:blur'=>Param('BlurFactor'))
    if Param('BlurFactor');
  $status=$image->AdaptiveResize(geometry=>$geometry,filter=>$filter)
    if Param('Algorithm') eq 'adaptive resize *';
  $status=$image->LiquidRescale(geometry=>$geometry) if
    Param('Algorithm') eq 'liquid rescale *';
  $status=$image->Resize(geometry=>$geometry,filter=>$filter) if
    Param('Algorithm') eq 'resize *';
  $status=$image->Scale($geometry) if Param('Algorithm') eq 'scale *';
  $status=$image->Sample($geometry) if Param('Algorithm') eq 'sample *';
  $status=$image->Magnify() if Param('Algorithm') eq 'double size';
  $status=$image->Minify() if Param('Algorithm') eq 'half size';
  $status=$image->Extent(geometry=>$geometry,background=>
    Param('BackgroundColor')) if Param('Algorithm') eq 'extent *';
  $status=$image->Resample(density=>$geometry,filter=>$filter) if
    Param('Algorithm') eq 'resample *';
  $status=$image->Thumbnail($geometry) if Param('Algorithm') eq
    'thumbnail *';
  Error($status,Param('Name')) if "$status";
  #
  # Write image.
  #
  CreateWorkDirectory(1);
  Header(GetTitle($image));
  $status=$image->Write(filename=>'MagickStudio.mpc');
  Error($status,Param('Name')) if "$status";
  ViewForm($image);
}

#
# Resize image form.
#
sub ResizeForm
{
  my($height, $image, @OptionTypes, $path, $width);

  @OptionTypes=
  [
    'resize *',
    'adaptive resize *',
    'double size',
    'extent *',
    'half size',
    'liquid rescale *',
    'resample *',
    'sample *',
    'scale *',
    'thumbnail *'
  ];

  #
  # Read image.
  #
  $path=WorkPath(1);
  $image=Image::Magick->new;
  ($width,$height)=$image->Ping("$path/MagickStudio.mpc");
  $q->delete('Geometry');
  #
  # Display Resize form.
  #
  Header(GetTitle(undef));
  print <<XXX;
<div class="card shadow-sm border-0 mb-4">
  <div class="card-body p-4">
    <h1 class="h5 fw-bold mb-2">Resize Image</h1>
    <p class="text-secondary mb-0">To <a href="$DocumentDirectory/Resize.html" target="help" class="text-decoration-none">resize</a> your image, specify dimensions and method (* requires parameter). Press <strong>Resize</strong> to process.</p>
  </div>
</div>
XXX
  ;
  print $q->start_form(-method=>'POST');
  print $q->hidden(-name=>'CacheID'), "\n";
  print $q->hidden(-name=>'SessionID'), "\n";
  print $q->hidden(-name=>'Path'), "\n";
  print $q->hidden(-name=>'ToolType'), "\n";
  print $q->hidden(-name=>'Name'), "\n";
  print $q->hidden(-name=>'Magick'), "\n";
  print $q->hidden(-name=>'Action',-class=>'btn btn-primary',-value=>'resize'), "\n";
  
  print "<div class=\"card shadow-sm border-0 mb-4\">\n";
  print "<div class=\"card-body p-4\">\n";
  print "<div class=\"form-floating mb-3\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Geometry',-name=>'Geometry',-size=>25,-value=>"$width" . 'x' . "$height",-placeholder=>'Image Size'), "\n";
  print "<label for=\"Geometry\">Image Size</label>\n";
  print "<div class=\"form-text\" id=\"Geometry-hint\" aria-live=\"polite\"></div>\n";
  print "</div>\n";

  print ChoiceGroup(type=>'radio',name=>'Algorithm',label=>"Scaling Method",
    values=>$OptionTypes[0],default=>'resize *',target=>'Geometry',hints=>\%ResizeHints);

  print SubmitRow('resize');
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"card shadow-sm border-0 mb-4\">\n";
  print "<div class=\"card-header bg-body-tertiary fw-bold border-0 py-3 px-4\">Resize Properties</div>\n";
  print "<div class=\"card-body p-4\">\n";
  print "<div class=\"row g-3 mb-3\">\n";
  
  my @filter_types=OptionList('filter');
  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'FilterType',-name=>'FilterType',-values=>[@filter_types]), "\n";
  print "<label for=\"FilterType\">Filter</label>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'SupportFactor',-name=>'SupportFactor',-size=>25,-value=>'0.0',-placeholder=>'Support'), "\n";
  print "<label for=\"SupportFactor\">Support</label>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'BlurFactor',-name=>'BlurFactor',-size=>25,-value=>'1.0',-placeholder=>'Blur'), "\n";
  print "<label for=\"BlurFactor\">Blur</label>\n";
  print "</div>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"row g-3\">\n";
  my @gravity_types=OptionList('gravity');
  print "<div class=\"col-md-6\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'Gravity',-name=>'Gravity',-values=>[@gravity_types]), "\n";
  print "<label for=\"Gravity\">Gravity</label>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"col-md-6\">\n";
  print ColorField('BackgroundColor','none','Background Color');
  print "</div>\n";
  print "</div>\n";

  print "</div>\n";
  print "</div>\n";
  print SubmitRow('resize','mb-4');
  print $q->end_form, "\n";
  Trailer(1);
}

#
# Restore query state from a file.
#
sub RestoreQueryState
{
  my($session, $path, $tooltype) = @_;

  my($filename);

  $filename=SessionFile($session,$tooltype);
  return unless defined($filename);
  open(my $fh,'<',$filename) || return;
  $q=CGI->new($fh);
  close($fh);
  $q->param(-name=>'Path',-value=>$path);
}

#
# Save query state to a file.
#
sub SaveQueryState
{
  my($session, $tooltype) = @_;

  my($filename, %secrets);

  $filename=SessionFile($session,$tooltype);
  Error('Unable to view image','your session has expired')
    unless defined($filename);
  #
  # Never write credentials to the session file.
  #
  for my $name ('Password','Passphrase')
  {
    $secrets{$name}=Param($name);
    $q->delete($name);
  }
  open(my $fh,'>',$filename) || Error('Unable to view image');
  $q->save($fh);
  print $fh "pid: $$\n";
  print $fh "image locator: ", Param('File'), "\n" if Param('File');
  print $fh "image locator: ", Param('URL'), "\n" if Param('URL');
  print $fh "server name: ", $q->server_name(), "\n" if $q->server_name();
  print $fh "remote addr: ", $q->remote_addr(), "\n" if $q->remote_addr();
  print $fh "remote ident: ", $q->remote_ident(), "\n" if $q->remote_ident();
  print $fh "remote user: ", $q->remote_user(), "\n" if $q->remote_user();
  print $fh "user name: ", $q->user_name(), "\n" if $q->user_name();
  print $fh "user agent: ", $q->user_agent(), "\n" if $q->user_agent();
  print $fh "time stamp: ", scalar(localtime), "\n";
  close($fh);
  for my $name (keys(%secrets))
  {
    $q->param(-name=>$name,-value=>$secrets{$name})
      if defined($secrets{$name});
  }
}

#
# Post a rate limit exception.
#
sub SendRateLimitError
{
  my($retry_after) = @_;

  $retry_after //= 15;
  $retry_after = 1 if $retry_after < 1;
  my $payload = encode_utf8(encode_json({
    code    => 'RATE_LIMIT_EXCEEDED',
    message => 'Rate limit exceeded',
    detail  => 'Please slow down and try again shortly.',
  }));
  print "Status: 429 Too Many Requests\r\n";
  print "Content-Type: application/json; charset=UTF-8\r\n";
  print "Retry-After: $retry_after\r\n";
  print "Content-Length: " . length($payload) . "\r\n";
  print "\r\n";
  print $payload;
}

#
# Print the standard HTML trailer.
#
sub Trailer
{
  my($display) = @_;

  my($feedback, $load_average, $session, $status_class, $status_label);

  #
  # Thumbnails of the current image and the clipboard go at the top of the
  # sidebar, where they stay in view beside the form being filled in.
  #
  $session='';
  if ($display)
    {
      my($filename, $height, $image, $name, $path, $thumbnails, $url, $width);

      $image=Image::Magick->new;
      $thumbnails='';
      $path="";
      $path=Param('Path') if IsWorkPath(Param('Path'));
      $filename="$path/MagickStudio.gif";
      if (($path ne '') && (-e $filename))
        {
          ($width,$height)=$image->Ping("$filename" . '[0]');
          $url=substr($path,length($DocumentRoot));
          $name=EscapeHTML(Param('Name') . '.' . Param('Magick'));
          $thumbnails.=<<XXX;
            <figure class="ms-figure">
              <a href="$NavURL;ToolType=View" title="View the image"><img alt="Current image thumbnail" src="$url/MagickStudio.gif" width="$width" height="$height" class="img-thumbnail shadow-sm" /></a>
              <figcaption class="small text-body-secondary text-truncate mt-1">$name</figcaption>
            </figure>
XXX
        }
      $filename=$DocumentRoot . $DocumentDirectory . '/clipboard/' .
        Param('SessionID') . '.gif';
      if (-e $filename)
        {
          ($width,$height)=$image->Ping("$filename" . '[0]');
          $url="$DocumentDirectory/clipboard/" . Param('SessionID') . '.gif';
          $thumbnails.=<<XXX;
            <figure class="ms-figure">
              <img alt="Clipboard image thumbnail" src="$url" width="$width" height="$height" class="img-thumbnail shadow-sm" />
              <figcaption class="small text-body-secondary mt-1">Clipboard</figcaption>
            </figure>
XXX
        }
      $session=<<XXX if length($thumbnails);
        <div class="card shadow-sm mb-4">
          <div class="card-header bg-body-tertiary fw-bold border-0 py-2 px-3 small">Your Image</div>
          <div class="card-body p-3 d-flex flex-wrap justify-content-center align-items-start gap-3">
$thumbnails          </div>
        </div>
XXX
    }
  print <<XXX;
    </main>

    <!-- Sidebar Column -->
    <aside class="col-lg-3">
      <div class="sidebar-sticky">
$session        <!-- Sponsor Card -->
        <div class="card im-card mb-4 overflow-hidden bg-gradient bg-primary bg-opacity-10 shadow-sm">
          <div class="card-body p-3 text-center">
            <img src="https://imagemagick.org/image/wizard.jpg" alt="ImageMagick Wizard" class="rounded shadow-sm mb-3 img-fluid" style="max-height: 190px;" loading="lazy">
            <p class="small text-body-secondary mb-3">Help sustain the free Magick Online Studio service.</p>
            <a href="https://github.com/sponsors/ImageMagick" target="_blank" rel="noopener" class="btn btn-sm btn-dark w-100 fw-semibold d-flex align-items-center justify-content-center gap-2">
              ❤️ Sponsor
            </a>
          </div>
        </div>
        <!-- Banner Ad Container -->
        <div class="text-center mb-4" style="min-height: 280px;">
          <ins class="adsbygoogle"
               style="display:block"
               data-ad-format="auto"
               data-ad-client="ca-pub-3129977114552745"
               data-full-width-responsive="true"
               data-ad-slot="1083537442"></ins>
          <script>
               (adsbygoogle = window.adsbygoogle || []).push({});
          </script>
        </div>
      </div>
    </aside>
  </div>
</div>
XXX
  ;
  #
  # Display the server health indicator.
  #
  $load_average=GetLoadAverage();
  $status_class="success";
  $status_label="Normal";
  if ($load_average >= (2*$LoadAverageThreshold/3))
    {
      $status_class="danger";
      $status_label="High Load";
    }
  elsif ($load_average >= ($LoadAverageThreshold/3))
    {
      $status_class="warning";
      $status_label="Moderate Load";
    }
  #
  # The comment form needs an image session, so offer it only when there is one.
  #
  $feedback='';
  $feedback=<<XXX if length($NavURL) && IsWorkPath(Param('Path'));
      <a href="$NavURL;ToolType=Comment" class="text-decoration-none">Feedback</a>
      <span class="text-body-tertiary" aria-hidden="true">&bull;</span>
XXX
  $feedback='';  # don't allow feedback other than Github discussion forum
  print <<XXX;
  <footer class="mt-5 py-4 border-top bg-body-tertiary">
  <div class="container-xl text-center">
    <div class="d-flex flex-wrap justify-content-center align-items-center gap-3 mb-2 small">
      <a href="https://imagemagick.org/" target="_blank" rel="noopener" class="text-decoration-none">Documentation</a>
      <span class="text-body-tertiary" aria-hidden="true">&bull;</span>
      <a href="https://github.com/ImageMagick/MagickStudio/discussions" target="_blank" rel="noopener" class="text-decoration-none">Community</a>
      <span class="text-body-tertiary" aria-hidden="true">&bull;</span>
$feedback      <span class="text-body-secondary d-inline-flex align-items-center gap-2" title="Server load: $load_average">
        <span class="ms-dot bg-$status_class" aria-hidden="true"></span>
        <span>Status: $status_label</span>
      </span>
    </div>
    <p class="text-secondary small mb-0">&copy; 1999 ImageMagick Studio LLC</p>
  </div>
  </footer>

  <!-- Floating Back to Top Button (Bottom Right) -->
  <button type="button"
          id="backToTopBtn"
          class="btn btn-primary rounded-circle shadow d-flex align-items-center justify-content-center"
          aria-label="Back to top"
          title="Back to top">
    <svg xmlns="http://www.w3.org/2000/svg" width="20" height="20" fill="currentColor" viewBox="0 0 16 16" aria-hidden="true">
      <path fill-rule="evenodd" d="M8 15a.5.5 0 0 0 .5-.5V2.707l3.146 3.147a.5.5 0 0 0 .708-.708l-4-4a.5.5 0 0 0-.708 0l-4 4a.5.5 0 1 0 .708.708L7.5 2.707V14.5a.5.5 0 0 0 .5.5z"/>
    </svg>
  </button>

  <!-- Javascript assets -->
  <script src="https://cdn.jsdelivr.net/npm/bootstrap\@5.3.8/dist/js/bootstrap.bundle.min.js" integrity="sha384-FKyoEForCGlyvwx9Hj09JcYn3nv7wiPVlz7YYwJrWVcXK/BmnVDxM+D2scQbITxI" crossorigin="anonymous"></script>
XXX
  ;
  #
  # Interface behavior.  Every feature below is an enhancement: with scripts
  # disabled each form still submits exactly the same fields.
  #
  print <<'XXX';
  <script>
    (function() {
      'use strict';
      const each = (selector, fn, root) =>
        Array.prototype.forEach.call((root || document).querySelectorAll(selector), fn);

      // Back to top button.
      const backToTopBtn = document.getElementById('backToTopBtn');
      if (backToTopBtn) {
        const toggleVisibility = () => {
          backToTopBtn.classList.toggle('show', window.scrollY > 240);
        };
        window.addEventListener('scroll', toggleVisibility, { passive: true });
        backToTopBtn.addEventListener('click', () => {
          window.scrollTo({ top: 0, behavior: 'smooth' });
        });
        toggleVisibility();
      }

      // Explain what the parameter means for the selected option.
      each('.ms-choices[data-target]', (group) => {
        const id = group.getAttribute('data-target');
        const field = document.getElementById(id);
        const hint = document.getElementById(id + '-hint');
        if (!field || !hint) return;
        const update = () => {
          const choice = group.querySelector('input:checked');
          hint.textContent = '';
          if (!choice) return;
          const uses = choice.getAttribute('data-param') === '1';
          field.classList.toggle('ms-unused', !uses);
          if (!uses) {
            hint.textContent = 'Not used by the selected option.';
            return;
          }
          const example = choice.getAttribute('data-example');
          hint.appendChild(document.createTextNode(
            choice.getAttribute('data-hint') || 'Required by the selected option.'));
          if (!example) return;
          const button = document.createElement('button');
          button.type = 'button';
          button.className = 'btn btn-link btn-sm p-0 align-baseline font-monospace ms-example';
          button.textContent = example;
          button.title = 'Use this value';
          button.addEventListener('click', () => {
            field.value = example;
            field.focus();
          });
          hint.appendChild(document.createTextNode(' Example: '));
          hint.appendChild(button);
        };
        group.addEventListener('change', update);
        if (field.form) field.form.addEventListener('reset', () => setTimeout(update, 0));
        window.addEventListener('pageshow', update);
        update();
      });

      // Keep each color picker in step with its text field.  ImageMagick
      // accepts values a picker cannot show (none, rgba(...), ...), so the
      // text field stays the source of truth.
      const probe = document.createElement('canvas').getContext('2d');
      const toHex = (value) => {
        value = (value || '').trim();
        if (!probe || !value) return null;
        probe.fillStyle = '#000001';
        probe.fillStyle = value;
        const first = probe.fillStyle;
        probe.fillStyle = '#000002';
        probe.fillStyle = value;
        return (first === probe.fillStyle) && /^#[0-9a-f]{6}$/i.test(first) ? first : null;
      };
      each('input[type="color"][data-color-for]', (picker) => {
        const text = document.getElementById(picker.getAttribute('data-color-for'));
        if (!text) return;
        const sync = () => {
          const hex = toHex(text.value);
          picker.classList.toggle('ms-color-unset', !hex);
          if (hex) picker.value = hex;
        };
        picker.addEventListener('input', () => {
          text.value = picker.value;
          picker.classList.remove('ms-color-unset');
        });
        text.addEventListener('input', sync);
        if (text.form) text.form.addEventListener('reset', () => setTimeout(sync, 0));
        window.addEventListener('pageshow', sync);
        sync();
      });

      // Type to narrow a long list.  The selected entry always stays listed.
      each('input[data-filter-for]', (box) => {
        const list = document.getElementById(box.getAttribute('data-filter-for'));
        if (!list) return;
        const all = Array.prototype.slice.call(list.options);
        box.addEventListener('input', () => {
          const needle = box.value.trim().toLowerCase();
          const chosen = all.filter((option) => option.selected);
          while (list.firstChild) list.removeChild(list.firstChild);
          all.forEach((option) => {
            if (!needle || (chosen.indexOf(option) >= 0) ||
                (option.text.toLowerCase().indexOf(needle) >= 0))
              list.appendChild(option);
          });
          chosen.forEach((option) => { option.selected = true; });
        });
        box.addEventListener('keydown', (event) => {
          if (event.key === 'Enter') event.preventDefault();
        });
      });

      // Upload drop zone: accept a dropped file and warn about oversize files
      // before they are uploaded.
      each('.ms-dropzone', (zone) => {
        const input = zone.querySelector('input[type="file"]');
        const status = zone.querySelector('[data-dropzone-status]');
        if (!input || !status) return;
        const limit = parseInt(zone.getAttribute('data-max-bytes'), 10) || 0;
        const describe = () => {
          const file = input.files && input.files[0];
          zone.classList.remove('ms-too-large');
          status.textContent = '';
          if (!file) return;
          const size = file.size >= 1048576 ?
            (file.size / 1048576).toFixed(1) + ' MB' :
            Math.max(1, Math.round(file.size / 1024)) + ' KB';
          if (limit && (file.size >= limit)) {
            zone.classList.add('ms-too-large');
            status.textContent = file.name + ' is ' + size +
              ', which is over the upload limit. Choose a smaller file.';
          } else {
            status.textContent = file.name + ' (' + size + ') is ready to upload.';
          }
        };
        ['dragenter', 'dragover'].forEach((name) => zone.addEventListener(name, (event) => {
          event.preventDefault();
          zone.classList.add('ms-dragover');
        }));
        zone.addEventListener('dragleave', (event) => {
          if (!zone.contains(event.relatedTarget)) zone.classList.remove('ms-dragover');
        });
        zone.addEventListener('drop', (event) => {
          event.preventDefault();
          zone.classList.remove('ms-dragover');
          const files = event.dataTransfer && event.dataTransfer.files;
          if (!files || !files.length) return;
          try { input.files = files; } catch (e) { return; }
          describe();
        });
        input.addEventListener('change', describe);
        window.addEventListener('pageshow', describe);
      });

      // The canvas is scaled down to fit narrow windows.  Report the click in
      // image pixels rather than screen pixels so painting lands where the
      // visitor clicked.
      each('input[type="image"][data-natural-width]', (canvas) => {
        canvas.addEventListener('click', (event) => {
          const width = parseInt(canvas.getAttribute('data-natural-width'), 10);
          const height = parseInt(canvas.getAttribute('data-natural-height'), 10);
          const box = canvas.getBoundingClientRect();
          if (!canvas.form || !width || !height || !box.width || !box.height) return;
          if ((Math.abs(box.width - width) < 1) && (Math.abs(box.height - height) < 1)) return;
          if (!event.clientX && !event.clientY) return;  // keyboard activation
          event.preventDefault();
          const clamp = (value, max) => Math.max(0, Math.min(max - 1, Math.floor(value)));
          const point = {
            x: clamp((event.clientX - box.left) * width / box.width, width),
            y: clamp((event.clientY - box.top) * height / box.height, height)
          };
          Object.keys(point).forEach((axis) => {
            const name = canvas.name + '.' + axis;
            let field = canvas.form.elements[name];
            if (!field) {
              field = document.createElement('input');
              field.type = 'hidden';
              field.name = name;
              canvas.form.appendChild(field);
            }
            field.value = point[axis];
          });
          if (canvas.form.requestSubmit) canvas.form.requestSubmit();
          else canvas.form.submit();
        });
      });

      // Show that a request is under way and ignore accidental double submits.
      // The button is not disabled: a disabled button would drop its Action.
      const release = (form) => {
        form.removeAttribute('data-busy');
        form.classList.remove('ms-busy');
        each('button[aria-busy]', (button) => {
          button.removeAttribute('aria-busy');
          each('.spinner-border', (spinner) => button.removeChild(spinner), button);
        }, form);
      };
      each('main form', (form) => {
        form.addEventListener('submit', (event) => {
          if (form.getAttribute('data-busy')) {
            event.preventDefault();
            return;
          }
          form.setAttribute('data-busy', '1');
          form.classList.add('ms-busy');
          const button = (event.submitter && (event.submitter.tagName === 'BUTTON')) ?
            event.submitter : form.querySelector('button[type="submit"]');
          if (button) {
            const spinner = document.createElement('span');
            spinner.className = 'spinner-border spinner-border-sm me-2';
            spinner.setAttribute('aria-hidden', 'true');
            button.insertBefore(spinner, button.firstChild);
            button.setAttribute('aria-busy', 'true');
          }
          setTimeout(() => release(form), 30000);
        });
      });
      window.addEventListener('pageshow', () => each('form[data-busy]', release));
    })();
  </script>
XXX
  ;
  if ($Debug)
    {
      my($name);

      #
      # Display debugging information for an administrator.
      #
      print "<div class=\"container-xl\"><div class=\"card shadow-sm my-4 text-start\"><div class=\"card-body p-4\">\n";
      print "<h5 class=\"fw-bold mb-3\">CGI State Information</h5>\n";
      print "<ul class=\"list-group list-group-flush small\">\n";
      print "<li class=\"list-group-item\"><strong>Script:</strong> ", $0, "</li>\n";
      print "<li class=\"list-group-item\"><strong>Action:</strong> ", $action, "</li>\n";
      print "<li class=\"list-group-item\"><strong>Time:</strong> ", time-$timer, "s</li>\n";
      print "<li class=\"list-group-item\"><strong>Query state:</strong> <code>", $q->query_string, "</code></li>\n";
      print "</ul>\n";
      print "<div class=\"mt-3\">", $q->Dump, "</div>\n";
      print "<h6 class=\"fw-bold mt-4 mb-2\">Environment state</h6>\n";
      print "<ul class=\"list-unstyled small text-muted\">\n";
      print "<li><code>SponsorURL</code>: ", $SponsorURL, "</li>\n";
      print "<li><code>SponsorIcon</code>: ", $SponsorIcon, "</li>\n";
      print "<li><code>accept</code>: ", $q->Accept(), "</li>\n";
      print "<li><code>auth type</code>: ", $q->auth_type(), "</li>\n";
      print "<li><code>raw cookie</code>: ", $q->raw_cookie(), "</li>\n";
      print "<li><code>path info</code>: ", $q->path_info(), "</li>\n";
      print "<li><code>path translated</code>: ", $q->path_translated(), "</li>\n";
      print "<li><code>referer</code>: ", $q->referer(), "</li>\n";
      print "<li><code>local addr</code>: ", GetAddress($q->virtual_host()), "</li>\n";
      print "<li><code>remote addr</code>: ", $q->remote_addr(), "</li>\n";
      print "<li><code>remote ident</code>: ", $q->remote_ident(), "</li>\n";
      print "<li><code>remote host</code>: ", GetHostname($q->remote_host()), "</li>\n";
      print "<li><code>remote user</code>: ", $q->remote_user(), "</li>\n";
      print "<li><code>request method</code>: ", $q->request_method(), "</li>\n";
      print "<li><code>script name</code>: ", $q->script_name(), "</li>\n";
      print "<li><code>server name</code>: ", $q->server_name(), "</li>\n";
      print "<li><code>server software</code>: ", $q->server_software(), "</li>\n";
      print "<li><code>server port</code>: ", $q->server_port(), "</li>\n";
      print "<li><code>temporary directory</code>: ", $ENV{TMPDIR}, "</li>\n";
      print "<li><code>user agent</code>: ", $q->user_agent(), "</li>\n";
      print "<li><code>user name</code>: ", $q->user_name(), "</li>\n";
      print "<li><code>virtual host</code>: ", $q->virtual_host(), "</li>\n";
      print "<li><code>environment</code>: ", $q->http(), "</li>\n";
      print "<li><code>time stamp</code>: ", scalar(localtime), "</li>\n";
      print "</ul>\n";
      print "</div></div></div>\n";
    }
  print $q->end_html;
  die "FCGI_DONE\n";
}

#
# Transform image.
#
sub Transform
{
  my($color, $image, $parameter, $path, $status);

  #
  # Read image.
  #
  $path=WorkPath(1);
  $image=Image::Magick->new;
  $status=$image->Read("$path/MagickStudio.mpc");
  Error($status,Param('Name')) if $#$image < 0;
  #
  # Transform image.
  #
  $parameter=Param('Parameter');
  CheckImageArea($parameter,$image) if Param('Option') eq 'splice *';
  $image->Set(fuzz=>Param('Fuzz')) if Param('Fuzz');
  $image->Set(background=>Param('BackgroundColor'));
  $image->Set(gravity=>Param('Gravity'));
  $status=$image->AffineTransform([split(/[ ,]+/,$parameter)]) if
    Param('Option') eq 'affine *';
  $status=$image->AutoOrient() if Param('Option') eq 'auto-orient';
  $status=$image->Trim() if Param('Option') eq 'trim';
  $status=$image->Crop("$parameter") if Param('Option') eq 'crop *';
  $status=$image->Chop("$parameter") if Param('Option') eq 'chop *';
  if (Param('Option') =~ /^(?:coalesce|flatten|layers)\z/)
    {
      my($result);

      #
      # These methods return a new image sequence rather than a status.
      #
      $result=$image->Coalesce() if Param('Option') eq 'coalesce';
      $result=$image->Flatten() if Param('Option') eq 'flatten';
      $result=$image->Layers(method=>Param('LayerMethod'))
        if Param('Option') eq 'layers';
      Error($result,Param('Name')) if !ref($result);
      $image=$result;
    }
  $status=$image->Colorspace(Param('Colorspace')) if
    Param('Option') eq 'colorspace';
  $status=$image->Deconstruct() if Param('Option') eq 'deconstruct';
  $status=$image->Deskew($parameter) if Param('Option') eq 'deskew';
  $status=$image->Flop() if Param('Option') eq 'flop';
  $status=$image->Flip() if Param('Option') eq 'flip';
  $status=$image->Rotate(90) if Param('Option') eq 'rotate right';
  $status=$image->Rotate(-90) if Param('Option') eq 'rotate left';
  $color='none';
  $color=Param('BackgroundColor') if Param('BackgroundColor');
  $status=$image->Rotate(degrees=>$parameter,background=>$color) if
    Param('Option') eq 'rotate *';
  $status=$image->Shave("$parameter") if Param('Option') eq 'shave *';
  $status=$image->Shear("$parameter") if Param('Option') eq 'shear *';
  $status=$image->Splice("$parameter") if Param('Option') eq 'splice *';
  $status=$image->Roll("$parameter") if Param('Option') eq 'roll *';
  $image->Set(page=>'0x0+0+0') if Param('Repage') eq 'on';
  $status=$image->Transpose() if Param('Option') eq 'transpose';
  $status=$image->Transverse() if Param('Option') eq 'transverse';
  $status=$image->UniqueColors() if Param('Option') eq 'unique colors';
  Error($status,Param('Name')) if "$status";
  #
  # Write image.
  #
  CreateWorkDirectory(1);
  Header(GetTitle($image));
  $status=$image->Write(filename=>'MagickStudio.mpc');
  Error($status,Param('Name')) if "$status";
  ViewForm($image);
}

#
# Transform image form.
#
sub TransformForm
{
  my @OptionTypes=
  [
    'affine *',
    'auto-orient',
    'chop *',
    'colorspace',
    'coalesce',
    'crop *',
    'deconstruct',
    'deskew',
    'flatten',
    'flip',
    'flop',
    'layers',
    'roll *',
    'rotate *',
    'rotate left',
    'rotate right',
    'shave *',
    'shear *',
    'splice *',
    'transpose',
    'transverse',
    'trim',
    'unique colors'
  ];

  #
  # Display Transform form.
  #
  Header(GetTitle(undef));
  print <<XXX;
<div class="card shadow-sm border-0 mb-4">
  <div class="card-body p-4">
    <h1 class="h5 fw-bold mb-2">Transform Image</h1>
    <p class="text-secondary mb-0">To <a href="$DocumentDirectory/Transform.html" target="help" class="text-decoration-none">transform</a> your image, specify the method and supply parameters if required (*). Press <strong>Transform</strong> to continue.</p>
  </div>
</div>
XXX
  ;
  print $q->start_form(-method=>'POST');
  print $q->hidden(-name=>'CacheID'), "\n";
  print $q->hidden(-name=>'SessionID'), "\n";
  print $q->hidden(-name=>'Path'), "\n";
  print $q->hidden(-name=>'ToolType'), "\n";
  print $q->hidden(-name=>'Name'), "\n";
  print $q->hidden(-name=>'Magick'), "\n";
  print $q->hidden(-name=>'Action',-class=>'btn btn-primary',-value=>'transform'), "\n";
  
  print "<div class=\"card shadow-sm border-0 mb-4\">\n";
  print "<div class=\"card-body p-4\">\n";
  print ChoiceGroup(type=>'radio',name=>'Option',label=>"Choose Transform",
    values=>$OptionTypes[0],default=>'trim',target=>'Parameter',hints=>\%TransformHints);
  print "<div class=\"form-floating mb-3\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Parameter',-name=>'Parameter',-size=>25,-placeholder=>'Parameter'), "\n";
  print "<label for=\"Parameter\">Parameter</label>\n";
  print "<div class=\"form-text\" id=\"Parameter-hint\" aria-live=\"polite\"></div>\n";
  print "</div>\n";

  print SubmitRow('transform');
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"card shadow-sm border-0 mb-4\">\n";
  print "<div class=\"card-header bg-body-tertiary fw-bold border-0 py-3 px-4\">Transform Properties</div>\n";
  print "<div class=\"card-body p-4\">\n";
  print "<div class=\"row g-3 mb-3\">\n";
  
  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Fuzz',-name=>'Fuzz',-size=>25,-value=>'0%',-placeholder=>'Fuzz'), "\n";
  print "<label for=\"Fuzz\"><a href=\"$DocumentDirectory/Fuzz.html\" target=\"help\" class=\"text-decoration-none\">Fuzz</a></label>\n";
  print "</div>\n";
  print "</div>\n";

  my @gravity_types=OptionList('gravity');
  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'Gravity',-name=>'Gravity',-values=>[@gravity_types]), "\n";
  print "<label for=\"Gravity\">Gravity</label>\n";
  print "</div>\n";
  print "</div>\n";

  my @colorspace_types=OptionList('colorspace');
  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'Colorspace',-name=>'Colorspace',-values=>[@colorspace_types],-default=>'sRGB'), "\n";
  print "<label for=\"Colorspace\"><a href=\"https://imagemagick.org/command-line-options/#colorspace\" target=\"help\" class=\"text-decoration-none\">Colorspace</a></label>\n";
  print "</div>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"row g-3 mb-3\">\n";
  my @layer_types=OptionList('layers');
  print "<div class=\"col-md-6\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'LayerMethod',-name=>'LayerMethod',-values=>[@layer_types],-default=>'Optimize'), "\n";
  print "<label for=\"LayerMethod\">Layer Method</label>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"col-md-6\">\n";
  print ColorField('BackgroundColor','none','Background Color');
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"mt-3\">\n";
  print "<h6 class=\"fw-bold mb-3\">Miscellaneous options</h6>\n";
  print "<div class=\"form-check\">\n";
  print $q->checkbox(-class=>'form-check-input',-name=>'Repage',-checked=>'true',-label=>' Reset page geometry.'), "\n";
  print "</div>\n";
  print "</div>\n";

  print "</div>\n";
  print "</div>\n";
  print SubmitRow('transform','mb-4');
  print $q->end_form, "\n";
  Trailer(1);
}

#
# Upload image.
#
sub Upload
{
  my($basename, $density, $filename, $format, $handle, $image, $magick,
     $meta, $path, $scene, $session, $size, $status, $upload_format);

  #
  # Expire files.
  #
  ExpireWorkFiles();
  #
  # Validate the upload parameters.
  #
  Error('You must specify either an image filename or URL') unless
    (Param('File') || Param('URL') || Param('Meta'));
  $upload_format=Param('Format');
  $upload_format='Implicit' unless length($upload_format);
  Error('Unsupported image format',$upload_format) unless
    grep { $_ eq $upload_format } @UploadTypes;
  $format='';
  $format=$upload_format . ':' if $upload_format ne 'Implicit';
  $scene='';
  if (length(Param('Scene')))
    {
      Error('Invalid scene',Param('Scene')) unless
        Param('Scene') =~ /^\d+(?:-\d+)?(?:,\d+(?:-\d+)?)*\z/;
      $scene='[' . Param('Scene') . ']';
    }
  $density=Param('Density');
  Error('Invalid density',$density) if length($density) &&
    ($density !~ /^\d{1,4}(?:\.\d+)?(?:x\d{1,4}(?:\.\d+)?)?\z/);
  $size=Param('SizeGeometry');
  Error('Invalid image size',$size) if length($size) &&
    ($size !~ /^\d+(?:x\d+)?(?:[-+]\d+)?\z/);
  CheckImageArea($size);
  #
  # Copy the image to MagickStudio.dat in a new work directory.
  #
  CreateWorkDirectory(undef);
  $path=Param('Path');
  $magick='';
  $handle=$q->upload('File');
  if (Param('File'))
    {
      #
      # Copy the uploaded file.
      #
      $filename=Param('File');
      Error('Unable to read image file',$filename) unless
        defined($handle) && copy($handle,'MagickStudio.dat');
    }
  elsif (Param('URL'))
    {
      $filename=Param('URL');
      if ($filename !~ /\/$/)
        {
          #
          # Copy the HTTP content.
          #
          FetchURL($filename,'MagickStudio.dat');
          $format='html:' if ($format eq '') && ($filename =~ /\.html?$/i);
        }
      else
        {
          #
          # Copy all the images in the HTTP directory.
          #
          FetchImages($filename,undef,0);
          $image=Image::Magick->new;
          CheckImageExtent($image,'*');
          $status=$image->Read('*');
          Error($status,Param('Name')) if $#$image < 0;
          $magick=$image->Get('magick');
          #
          # The work directory is published by the web server: do not leave
          # files there exactly as a remote site sent them (e.g. scripted SVG).
          #
          unlink(grep { -f $_ } glob('*'));
          $image->Set(magick=>'mpc');
          $status=$image->Write('MagickStudio.dat');
          Error($status,Param('Name')) if "$status";
          $format='mpc:';
          chop($filename);
        }
      $filename=~s/[?#].*$//s;
    }
  else
    {
      #
      # Generate the image from the Meta string, e.g. xc:white.
      #
      $meta=Param('Meta');
      Error('You must specify either an image filename or URL')
        if $upload_format eq 'Implicit';
      Error('Unsupported image format',
        "$upload_format requires an image file or URL")
        unless $MetaTypes{$upload_format};
      $filename=SafeText($meta);
      if ($upload_format eq 'text')
        {
          #
          # The text coder reads a file; render the Meta string itself.
          #
          open(my $fh,'>','MagickStudio.txt') ||
            Error('Unable to read image file');
          print $fh $meta, "\n";
          close($fh);
          $filename="$path/MagickStudio.txt";
        }
      $image=Image::Magick->new;
      $image->Set(font=>$DefaultFont);
      $image->Set(density=>$density) if length($density);
      $image->Set(size=>$size) if length($size);
      $status=$image->Read("$format$filename$scene");
      Error($status,Param('Name')) if $#$image < 0;
      unlink('MagickStudio.txt');
      $magick='png';
      $image->Set(magick=>'mpc');
      $status=$image->Write('MagickStudio.dat');
      Error($status,Param('Name')) if "$status";
      $filename=$meta;
      $format='mpc:';
      $scene='';
    }
  Error('Unable to read image file',$filename)
    unless (-f 'MagickStudio.dat') && (-s 'MagickStudio.dat');
  Error('Image size exceeds maximum allowable',$filename)
    unless (-s 'MagickStudio.dat') < (1024*$MaxFilesize);
  #
  # Read image.
  #
  $image=Image::Magick->new;
  $image->Set(font=>$DefaultFont);
  $image->Set(density=>$density) if length($density);
  $image->Set(size=>$size) if length($size);
  CheckImageExtent($image,"$format$path/MagickStudio.dat$scene");
  $status=$image->Read("$format$path/MagickStudio.dat$scene");
  Error($status,Param('Name')) if $#$image < 0;
  $magick=$image->Get('magick') if uc($image->Get('magick')) ne 'MPC';
  unlink('MagickStudio.dat');
  if (length(Param('Passphrase')) > 0)
    {
      my($passphrase);

      $passphrase=Param('Passphrase');
      $image->Decipher($passphrase);
    }
  if (defined(Param('Channel')))
    {
      my($channel);

      $channel=Param('Channel');
      $image->Separate($channel) unless $channel eq 'All';
    }
  $basename=$filename;
  $basename=~s/^.*[:\\\/]//s;
  $basename=~s/\.[^.]*$//;
  $basename=SafeBasename($basename);
  $q->param(-name=>'Name',-value=>$basename);
  $magick=lc($magick);
  $magick='png' if ($magick !~ /^[a-z0-9][a-z0-9+-]{0,31}\z/) ||
    $UnsafeFormats{$magick} || $MetaTypes{$magick};
  $q->param(-name=>'Magick',-value=>$magick);
  $session=RandomToken();
  if (defined(Param('SessionID')))
    {
      my($clipboard, $clipboard_file);

      #
      # Carry the clipboard over to the new session.
      #
      $clipboard_file=$DocumentRoot . $DocumentDirectory . '/clipboard/' .
        Param('SessionID') . '.mpc';
      $clipboard=Image::Magick->new;
      $status=$clipboard->Read($clipboard_file);
      push(@$image,@$clipboard) if defined(Param('Append'));
      if ($#$clipboard >= 0)
        {
          $clipboard_file=$DocumentRoot . $DocumentDirectory . '/clipboard/' .
            $session;
          $status=$clipboard->Write(filename=>"$clipboard_file.mpc");
          Error($status,Param('Name')) if "$status";
          $clipboard=$clipboard->Coalesce();
          $clipboard->Resize($IconSize);
          $status=$clipboard->Write("$clipboard_file.gif");
          Error($status,Param('Name')) if "$status";
        }
    }
  $q->param(-name=>'SessionID',-value=>$session);
  SaveQueryState($session,'Upload');
  $q->delete('File');
  $q->delete('URL');
  #
  # Write image.
  #
  Header(GetTitle($image));
  $status=$image->Write(filename=>'MagickStudio.mpc');
  Error($status,Param('Name')) if "$status";
  ViewForm($image);
}

#
# Get the name of a file to use as input by the MagickStudio tools.
#
sub UploadForm
{
  my($action, $bytes, $filename, $limit, $url, $version);

  #
  # Display input image form.
  #
  ExitIfBusy();
  $url=$q->script_name();
  $q->delete('ToolType');
  $q->param(-name=>'ToolType',-value=>'Upload');
  Header("Magick Online Studio");
  print <<XXX;
<div class="card shadow-sm border-0 mb-4">
  <div class="card-body p-4">
    <h1 class="h4 card-title fw-bold mb-3">Welcome to Magick Online Studio</h1>
    <p class="card-text text-secondary lead mb-0">Choose an image from your device or paste its URL, then press <span class="fw-bold">View Image</span> to start editing or converting.</p>
  </div>
</div>
XXX
  ;
  $version=Image::Magick->VERSION;
  $version=Image::Magick::Q8->VERSION if !defined($version);
  $version=Image::Magick::Q8HDRI->VERSION if !defined($version);
  $version=Image::Magick::Q16->VERSION if !defined($version);
  $version=Image::Magick::Q16HDRI->VERSION if !defined($version);
  $version=Image::Magick::Q32->VERSION if !defined($version);
  $version=Image::Magick::Q32HDRI->VERSION if !defined($version);
  $action=$url . "?CacheID=" . Param('CacheID') .  ";Action=view";
  $limit=sprintf('%.0f MB',$MaxFilesize/1024);
  $bytes=1024*$MaxFilesize;
  print $q->start_multipart_form(-action=>$action,-method=>'POST');
  print $q->hidden(-name=>'SessionID'), "\n";
  print <<XXX;
<div class="card shadow-sm border-0 mb-4">
  <div class="card-body p-4">
    <div class="ms-dropzone mb-3" data-max-bytes="$bytes">
      <svg xmlns="http://www.w3.org/2000/svg" width="40" height="40" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" class="text-primary mb-2" aria-hidden="true">
        <path d="M12 16V4"/><path d="m7 9 5-5 5 5"/><path d="M4 16v3a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-3"/>
      </svg>
      <label for="File" class="d-block fw-semibold mb-1">Choose an image, or drop one here</label>
      <p class="small text-body-secondary mb-3">Most image formats are accepted, up to $limit. <a href="$DocumentDirectory/Filename.html" target="help" class="ms-help">About filenames</a></p>
XXX
  ;
  print $q->filefield(-class=>'form-control mx-auto',-id=>'File',-name=>'File',-size=>50,-maxlength=>1024,-style=>'max-width: 30rem;'), "\n";
  print "<div class=\"small mt-2\" data-dropzone-status aria-live=\"polite\"></div>\n";
  print "</div>\n";

  print "<div class=\"ms-or\">or</div>\n";
  print "<div class=\"form-floating mb-3\">\n";
  print $q->textfield(-class=>'form-control',-id=>'URL',-name=>'URL',-size=>50,-placeholder=>'URL',-inputmode=>'url',-autocapitalize=>'off',-autocomplete=>'off',-spellcheck=>'false'), "\n";
  print "<label for=\"URL\"><a href=\"$DocumentDirectory/URL.html\" target=\"help\" class=\"text-decoration-none\">Image URL</a></label>\n";
  print "<div class=\"form-text\">A web address that begins with http:// or https://. End it with a slash to fetch every image in that directory.</div>\n";
  print "</div>\n";

  $filename=$DocumentRoot . $DocumentDirectory . '/clipboard/' .
    Param('SessionID')  . '.mpc';
  if ((-e $filename) && defined(Param('SessionID')))
    {
      print "<div class=\"form-check mb-3\">\n";
      print $q->checkbox(-class=>'form-check-input',-name=>'Append',-label=>' Append to clipboard image.'), "\n";
      print "</div>\n";
    }

  print SubmitRow('view');
  print "</div>\n";
  print "</div>\n";

  print <<XXX;
<div class="alert alert-secondary shadow-sm border-0 mb-4">
  New here? <a href="$url?URL=@{[ uri_escape($ExampleImage) ]};Action=view" class="alert-link">Try the example image</a> to explore the features of <code>Magick Online Studio</code>, version $version.
</div>

<details class="card shadow-sm border-0 mb-4 ms-advanced">
  <summary class="card-header bg-body-tertiary fw-bold border-0 py-3 px-4">Advanced Upload Options</summary>
  <div class="card-body p-4">
    <p class="text-secondary mb-4">Optional settings for selecting frames or reading raw formats (RGB, GRAY). To generate an image instead of uploading one, choose a Format such as <code>xc</code>, <code>gradient</code>, or <code>plasma</code> and describe it in Meta.</p>
XXX
  ;
  print "<div class=\"row g-3 mb-3\">\n";
  print "<div class=\"col-md-6\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'SizeGeometry',-name=>'SizeGeometry',-size=>25,-value=>'320x240',-placeholder=>'Size'), "\n";
  print "<label for=\"SizeGeometry\"><a href=\"$DocumentDirectory/Size.html\" target=\"help\" class=\"text-decoration-none\">Size</a></label>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"col-md-6\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'Format',-name=>'Format',-values=>[@UploadTypes]), "\n";
  print "<label for=\"Format\"><a href=\"$DocumentDirectory/Format.html\" target=\"help\" class=\"text-decoration-none\">Format</a></label>\n";
  print "</div>\n";
  print "</div>\n";
  print "</div>\n";

  my @interlace_types=OptionList('interlace');
  print "<div class=\"row g-3 mb-3\">\n";
  print "<div class=\"col-md-6\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Meta',-name=>'Meta',-size=>25,-value=>'white',-placeholder=>'Meta'), "\n";
  print "<label for=\"Meta\"><a href=\"$DocumentDirectory/Meta.html\" target=\"help\" class=\"text-decoration-none\">Meta</a></label>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"col-md-6\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'Interlace',-name=>'Interlace',-values=>[@interlace_types],-default=>'None'), "\n";
  print "<label for=\"Interlace\"><a href=\"$DocumentDirectory/Interlace.html\" target=\"help\" class=\"text-decoration-none\">Interlace</a></label>\n";
  print "</div>\n";
  print "</div>\n";
  print "</div>\n";

  my @channels=OptionList('channel');
  print "<div class=\"row g-3 mb-3\">\n";
  print "<div class=\"col-md-6\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Scene',-name=>'Scene',-size=>25,-placeholder=>'Scene'), "\n";
  print "<label for=\"Scene\"><a href=\"$DocumentDirectory/Scene.html\" target=\"help\" class=\"text-decoration-none\">Scene</a></label>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"col-md-6\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'Channel',-name=>'Channel',-values=>[@channels],-default=>'All'), "\n";
  print "<label for=\"Channel\"><a href=\"$DocumentDirectory/Channel.html\" target=\"help\" class=\"text-decoration-none\">Channel</a></label>\n";
  print "</div>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"row g-3\">\n";
  print "<div class=\"col-md-6\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Passphrase',-name=>'Passphrase',-size=>25,-placeholder=>'Passphrase',-autocomplete=>'off'), "\n";
  print "<label for=\"Passphrase\"><a href=\"https://imagemagick.org/command-line-options/#encipher\" target=\"help\" class=\"text-decoration-none\">Passphrase</a></label>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"col-md-6\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Density',-name=>'Density',-size=>8,-value=>90,-placeholder=>'Density'), "\n";
  print "<label for=\"Density\">Density</label>\n";
  print "</div>\n";
  print "</div>\n";
  print "</div>\n";

  print "</div>\n";
  print "</details>\n";

  print <<XXX;
<div class="row g-4 mb-4">
  <div class="col-md-6">
    <div class="card shadow-sm border-0 h-100">
      <div class="card-header bg-body-tertiary fw-bold border-0 py-3 px-4">Privacy Notice</div>
      <div class="card-body p-4 text-secondary">
        <p class="card-text mb-0">Your privacy is safeguarded. Uploaded images are stored temporarily on secure local servers for processing and deleted automatically within a few hours. Images are accessible only to you.</p>
      </div>
    </div>
  </div>
  <div class="col-md-6">
    <div class="card shadow-sm border-0 h-100">
      <div class="card-header bg-body-tertiary fw-bold border-0 py-3 px-4">Liability Notice</div>
      <div class="card-body p-4 text-secondary">
        <p class="card-text mb-0">By using this service, you agree that ImageMagick Studio LLC is not liable for data loss or privacy issues. Use of this service is at your own risk. Ensure uploaded content complies with applicable laws.</p>
      </div>
    </div>
  </div>
</div>
XXX
  ;
  print $q->end_form, "\n";
  Trailer(1);
}

#
# View image.
#
sub View
{
  my($basename, $bordercolor, $extent, @extents, $fill, $i, $image, $method,
     $path, $points, $primitive, $status, %tile);

  #
  # Read image.
  #
  $path=WorkPath(1);
  $image=Image::Magick->new;
  @extents=$image->Ping("$path/MagickStudio.mpc");
  $extent=0;
  for ($i=0; $i < $#extents; $i+=4) { $extent+=$extents[$i]*$extents[$i+1]; }
  Error('Image extents exceeds maximum allowable',Param('Name'))
    if $extent && ($extent > (1024*$MaxImageExtent));
  $status=$image->Read("$path/MagickStudio.mpc");
  Error($status,Param('Name')) if $#$image < 0;
  if (defined(Param('Primitive')) && (Param('Primitive') ne 'None'))
    {
      #
      # Paint image.
      #
      $image->Set(fuzz=>Param('Fuzz')) if Param('Fuzz');
      $primitive=Param('Primitive');
      Error('Unsupported paint type',$primitive)
        unless $primitive =~ /^(?:Color|Matte)\z/;
      $basename=Param('Name');
      my $width=$image->Get('columns');
      my $height=$image->Get('rows');
      my $x=Param("$basename.x");
      my $y=Param("$basename.y");
      my $page=$image->Get('page');
      if ($page =~ /(\d+\.*\d*)x(\d+\.*\d*)\+(\d+\.*\d*)\+(\d+\.*\d*)/)
        {
          $width=$1;
          $height=$2;
          $x-=$3;
          $y-=$4;
        }
      $points=int($x) . ',' . int($y);
      $fill='none';
      $fill=Param('Color') if Param('Color');
      if ($fill eq '@clipboard')
        {
          my($tile);

          #
          # Paint with the clipboard image.
          #
          $tile=Image::Magick->new;
          $status=$tile->Read($DocumentRoot . $DocumentDirectory .
            '/clipboard/' . Param('SessionID') . '.mpc');
          Error($status,Param('Name')) if $#$tile < 0;
          %tile=(tile=>$tile);
          $fill='none';
        }
      $bordercolor='none';
      $bordercolor=Param('BorderColor') if Param('BorderColor');
      $method=Param('Method');
      Error('Unsupported paint method',$method)
        unless grep { $_ eq $method } OptionList('method');
      $status=$image->Draw(primitive=>$primitive,points=>$points,fill=>$fill,
        bordercolor=>$bordercolor,method=>$method,%tile);
      Error($status,Param('Name')) if "$status";
    }
  #
  # Write image.
  #
  CreateWorkDirectory(1);
  Header(GetTitle($image));
  $status=$image->Write(filename=>'MagickStudio.mpc');
  Error($status,Param('Name')) if "$status";
  ViewForm($image);
}

#
# Display View form.
#
sub ViewForm
{
  my($image) = @_;

  my($basename, $coalesce, $filesize, $format, $height, $icon, %mimes, $path,
    @PrimitiveTypes, $status, $url, $width);

  @PrimitiveTypes=
  (
    'None',
    'Color',
    'Matte'
  );

  #
  # Ensure image resources are within bounds.
  #
  $path=WorkPath(1);
  if (!$image)
    {
      #
      # Read image.
      #
      $image=Image::Magick->new;
      $status=$image->Read("$path/MagickStudio.mpc");
      Error($status,Param('Name')) if $#$image < 0;
      Header(GetTitle($image));
    }
  #
  # Convert the image to viewable format.
  #
  $coalesce=$image->Coalesce();
  Error($coalesce,Param('Name')) if !ref($coalesce);
  $icon=$coalesce->Clone();
  $icon->Resize($IconSize);
  $status=$icon->Write(filename=>'MagickStudio.gif');
  Error($status,Param('Name')) if "$status";
  $basename=Param('Name');
  $format='png';
  if ($#$coalesce > 0)
    {
      $format='gif';
      $coalesce->Set(loop=>0,delay=>800) if $coalesce->Get('iterations') == 1;
    }
  $coalesce->Set(interlace=>'none');
  $status=$coalesce->Write("$basename.$format");
  Error($status,Param('Name')) if "$status";
  #
  # Display View form.
  #
  ($width,$height)=$coalesce->Get('width','height');
  $url=substr($path,length($DocumentRoot));
  print <<XXX;
<div class="card shadow-sm border-0 mb-4">
  <div class="card-body p-4">
    <h1 class="h5 fw-bold mb-2">Image Canvas</h1>
    <p class="text-secondary mb-0">Use the menus above to edit, transform, or save your image. Click the image to read the color of a pixel, or choose a paint type below and click to paint. See <a href="https://imagemagick.org/">ImageMagick</a> for documentation.</p>
  </div>
</div>
XXX
  ;
  print $q->start_form(-method=>'POST');
  print $q->hidden(-name=>'CacheID'), "\n";
  print $q->hidden(-name=>'SessionID'), "\n";
  print $q->hidden(-name=>'Path'), "\n";
  print $q->hidden(-name=>'ToolType'), "\n";
  print $q->hidden(-name=>'Name'), "\n";
  print $q->hidden(-name=>'Magick'), "\n";
  print $q->hidden(-name=>'Action',-class=>'btn btn-primary',-value=>'view'), "\n";
  
  print "<div class=\"card shadow-sm border-0 mb-4 text-center\">\n";
  print "<div class=\"card-body p-3\">\n";
  #
  # The canvas is an image button: a click submits its coordinates.  Trailer()
  # corrects them when the browser has scaled the image to fit the window.
  #
  print "<div><div class=\"ms-canvas shadow-sm\">\n";
  print "<input type=\"image\" name=\"$basename\" src=\"$url/$basename.$format\" ",
    "width=\"$width\" height=\"$height\" ",
    "alt=\"$basename: click to read the color of a pixel or to paint\" ",
    "data-natural-width=\"$width\" data-natural-height=\"$height\" />\n";
  print "</div></div>\n";
  print "<div class=\"small text-body-secondary mt-2\">$basename.",
    EscapeHTML(Param('Magick')), " &middot; $width &times; $height pixels",
    ($#$coalesce > 0 ? ' &middot; ' . ($#$coalesce+1) . ' frames' : ''),
    "</div>\n";

  if (defined(Param("$basename.x")) || defined(Param("$basename.y")))
    {
      my $width=$coalesce->Get('columns');
      my $height=$coalesce->Get('rows');
      my $x=Param("$basename.x");
      my $y=Param("$basename.y");
      print "<div class=\"bg-body-tertiary rounded border p-2 mt-3 d-inline-block text-start small\"><samp>", int($x), ",", int($y), ": ";
      my $page=$coalesce->Get('page');
      if ($page =~ /(\d+\.*\d*)x(\d+\.*\d*)\+(\d+\.*\d*)\+(\d+\.*\d*)/)
        {
          $width=$1;
          $height=$2;
          $x-=$3;
          $y-=$4;
        }
      my $color=$coalesce->Get("pixel[$x,$y]");
      my ($red,$green,$blue,$alpha)=split(/[ ,]+/,$color);
      $red=100.0*$red/(Image::Magick->QuantumRange);
      $green=100.0*$green/(Image::Magick->QuantumRange);
      $blue=100.0*$blue/(Image::Magick->QuantumRange);
      $alpha=1.0-1.0*$alpha/(Image::Magick->QuantumRange);
      printf("<span class=\"ms-swatch me-1\" style=\"background:rgb(%.2f%%,%.2f%%,%.2f%%)\"></span>",
        $red,$green,$blue);
      print EscapeHTML($coalesce->QueryColorname(sprintf(
        'rgba(%.6f%%,%.6f%%,%.6f%%,%.6f)',$red,$green,$blue,1.0-$alpha)));
      my $depth=$coalesce->Get('depth');
      my $matte=$coalesce->Get('matte');
      if ($depth <= 8)
        {
          printf("  #%02X%02X%02X",int(255.0*$red/100.0),
            int(255.0*$green/100.0),int(255.0*$blue/100.0));
          printf("%02X",int(255.0-255.0*$alpha)) if $matte != 0;
        }
      else
        {
          if ($depth <= 16)
            {
              printf("  #%04X%04X%04X",int(65535.0*$red/100.0),
                int(65535.0*$green/100.0),int(65535.0*$blue/100.0));
              printf("%04X",65535.0-int(65535.0*$alpha)) if $matte != 0;
            }
          else
            {
              printf("  #%08X%08X%08X",int(4294967295.0*$red/100.0),
                int(4294967295.0*$green/100.0),int(4294967295.0*$blue/100.0));
              printf("%08X",4294967295.0-int(4294967295.0*$alpha)) if
                $matte != 0;
            }
        }
      print "</samp></div>\n";
    }
  if ($image->Get('error') != 0.0)
    {
      my $error=$image->Get('error');
      $error*=(Image::Magick->QuantumRange);
      print "<div class=\"bg-body-tertiary rounded border p-2 mt-2 d-inline-block text-start small\"><samp>";
      print 'Distortion: ' . $error . ' (' . $image->Get('error') . ')';
      print "</samp></div>\n";
    }
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"card shadow-sm border-0 mb-4\">\n";
  print "<div class=\"card-header bg-body-tertiary fw-bold border-0 py-3 px-4\">Paint Properties</div>\n";
  print "<div class=\"card-body p-4\">\n";
  print "<p class=\"text-secondary small mb-3\">These settings take effect the next time you click the image. While the paint type is None, a click only reports the color of the pixel.</p>\n";
  print "<div class=\"row g-3 mb-3\">\n";
  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->textfield(-class=>'form-control',-id=>'Fuzz',-name=>'Fuzz',-size=>25,-value=>'0%',-placeholder=>'Fuzz'), "\n";
  print "<label for=\"Fuzz\"><a href=\"$DocumentDirectory/Fuzz.html\" target=\"help\" class=\"text-decoration-none\">Fuzz</a></label>\n";
  print "</div>\n";
  print "</div>\n";

  my @method_types=OptionList('method');
  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'Method',-name=>'Method',-values=>[@method_types]), "\n";
  print "<label for=\"Method\"><a href=\"$DocumentDirectory/Paint.html\" target=\"help\" class=\"text-decoration-none\">Method</a></label>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"col-md-4\">\n";
  print "<div class=\"form-floating\">\n";
  print $q->popup_menu(-class=>'form-select',-id=>'Primitive',-name=>'Primitive',-values=>[@PrimitiveTypes]), "\n";
  print "<label for=\"Primitive\"><a href=\"$DocumentDirectory/Paint.html\" target=\"help\" class=\"text-decoration-none\">Paint Type</a></label>\n";
  print "</div>\n";
  print "</div>\n";
  print "</div>\n";

  print "<div class=\"row g-3\">\n";
  print "<div class=\"col-md-6\">\n";
  print ColorField('Color','none','Fill Color');
  print "</div>\n";

  print "<div class=\"col-md-6\">\n";
  print ColorField('BorderColor','none','Border Color');
  print "</div>\n";
  print "</div>\n";

  print "</div>\n";
  print "</div>\n";
  print $q->end_form, "\n";
  Trailer(undef);
}

#
# Display a warning.
#
sub Warning
{
  my($message, $qualifier) = @_;

  Header($message);
  $message=EscapeHTML($message);
  $qualifier=EscapeHTML($qualifier);
  print <<XXX;
<div class="card border-warning shadow-sm mb-4">
  <div class="card-body p-4 text-center">
    <div class="text-warning mb-3">
      <svg xmlns="http://www.w3.org/2000/svg" width="48" height="48" fill="currentColor" class="bi bi-exclamation-triangle-fill" viewBox="0 0 16 16">
        <path d="M8.982 1.566a1.13 1.13 0 0 0-1.96 0L.165 13.233c-.457.778.091 1.767.98 1.767h13.713c.889 0 1.438-.99.98-1.767L8.982 1.566zM8 5c.535 0 .954.462.9.995l-.35 3.507a.552.552 0 0 1-1.1 0L7.1 5.995A.905.905 0 0 1 8 5zm.002 6a1 1 0 1 1 0 2 1 1 0 0 1 0-2z"/>
      </svg>
    </div>
    <h4 class="card-title text-warning fw-bold mb-2">$message</h4>
    <p class="card-text text-secondary mb-3">$qualifier</p>
    <p class="text-secondary mb-0">Select a menu item above to continue.</p>
  </div>
</div>
XXX
  ;
  Trailer(1);  # ends the request; does not return
}

#
# FastCGI request loop.  Each pass through this loop services exactly one
# HTTP request; the Perl process itself stays resident between requests.
#
setpriority(0,0,getpriority(0,0)+4);  # be nice
$CGI::POST_MAX=1024*$MaxFilesize;
%Functions=
(
  'annotate'=>\&ChooseTool,
  'compare'=>\&ChooseTool,
  'composite'=>\&ChooseTool,
  'decorate'=>\&ChooseTool,
  'draw'=>\&ChooseTool,
  'effect'=>\&ChooseTool,
  'enhance'=>\&ChooseTool,
  'generate'=>\&ChooseTool,
  'identify'=>\&ChooseTool,
  'mogrify'=>\&Mogrify,
  'Mogrify'=>\&Mogrify,
  'output'=>\&ChooseTool,
  'quantize'=>\&ChooseTool,
  'resize'=>\&ChooseTool,
  'send'=>\&ChooseTool,
  'transform'=>\&ChooseTool,
  'upload'=>\&FileTransfer,
  'view'=>\&ChooseTool,
);
$request_count=0;
while ($q=CGI::Fast->new)
{
  my($error);

  $request_count++;
  eval
  {
    my($filename, $function);

    #
    # A request that runs away (e.g. an expensive F(x) expression) is ended
    # by the default SIGALRM action, which terminates this worker.  A Perl
    # handler would not do: it cannot interrupt a call into ImageMagick.
    #
    $SIG{ALRM}='DEFAULT';
    alarm($RequestTimeout) if $RequestTimeout;
    $timer=time;
    %seen=();
    $header=undef;
    $action=undef;
    if (RateLimitExceeded() != 0)
      {
        $!=0;
        SendRateLimitError($RateLimitWindow);
        die "FCGI_DONE\n";
      }
    Error('Unable to process your request',$q->cgi_error) if $q->cgi_error;
    ValidateRequest();
    $q->delete('CacheID');
    $q->param(-name=>'CacheID',-value=>rand($timer+$$));
    #
    # Choose function as determined by the query and environment.
    #
    $action=Param('Action');
    $q->delete('Action');
    #
    # New work (uploads or the upload form) is refused immediately when the
    # server is busy, before any image is read or any form is built.
    #
    ExitIfBusy() if defined(Param('File')) || defined(Param('URL')) ||
      !defined($action);
    Upload() if defined(Param('File')) || defined(Param('URL'));
    UploadForm() unless defined($action);
    $filename=SessionFile(Param('SessionID'),'Upload');
    UploadForm() unless defined($filename) && (-e $filename);
    Error('You must specify a filename or URL') unless Param('Path');
    $function=$Functions{$action};
    &$function() if defined($function);
    Error('Request failed due to malformed query');
  };
  $error=$@;
  alarm(0);
  $q=undef;
  $ENV{TMPDIR}=$DocumentRoot . $DocumentDirectory . "/tmp";
  if ($error && ($error !~ /^FCGI_DONE/))
    {
      #
      # An unexpected error escaped our own Error()/Warning() handling.
      # Log it and move on to the next request instead of letting it
      # kill the persistent worker.
      #
      warn "MagickStudio request error: $error";
    }
  #
  # Recycle the worker only after the current request has been served.
  #
  last if $MaxRequests && ($request_count >= $MaxRequests);
}
